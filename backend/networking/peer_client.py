"""HTTP client for calling other hubs."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx

from backend.discovery.registry import DeviceRegistry
from backend.errors import HubError, NotFoundError, PeerUnavailableError
from backend.models.common import Health
from backend.models.devices import Device, DeviceIdentity

log = logging.getLogger(__name__)

DEVICE_HEADER = "X-LGH-Device"
API = "/api/v1"


class PeerClient:
    def __init__(self, registry: DeviceRegistry, identity: Callable[[], DeviceIdentity]) -> None:
        self._registry = registry
        self._identity = identity
        # trust_env=False keeps LAN traffic away from system proxies, which VPN tools often set.
        self._http = httpx.AsyncClient(trust_env=False, timeout=httpx.Timeout(8.0, connect=4.0), follow_redirects=False)

    async def close(self) -> None:
        await self._http.aclose()

    def device(self, device_id: str) -> Device:
        device = self._registry.get(device_id)
        if device is None:
            raise NotFoundError("That device is no longer on the network.", code="device_not_found")
        return device

    def headers(self) -> dict[str, str]:
        return {DEVICE_HEADER: self._identity().device_id}

    async def hello(self, device: Device) -> None:
        """Introduce this hub over HTTP and confirm that the right device answers."""
        body = self._identity().model_dump()
        data = await self._send(device, "POST", "/peer/hello", json=body)
        try:
            answer = Health.model_validate(data)
        except ValueError as exc:
            raise PeerUnavailableError("The device gave an invalid answer.") from exc
        if answer.device_id != device.device_id:
            raise PeerUnavailableError("A different device answered at this address.")

    async def introduce(self, ip: str, port: int) -> bool:
        """Say hello to an address found by the TCP search. True if a hub answered."""
        url = f"http://{ip}:{port}{API}/peer/hello"
        try:
            response = await self._http.post(url, json=self._identity().model_dump(), headers=self.headers(), timeout=3.0)
            answer = Health.model_validate(response.json()) if response.is_success else None
        except (httpx.HTTPError, ValueError):
            return False
        if answer is None:
            return False
        self._registry.observe(answer, ip)
        return True

    async def request(
        self,
        device_id: str,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        content: AsyncIterator[bytes] | None = None,
        timeout: httpx.Timeout | None = None,
    ) -> Any:
        """Call a peer endpoint and return its JSON. Introduces this hub first when needed."""
        device = self.device(device_id)
        call = {"json": json, "params": params, "headers": headers, "content": content, "timeout": timeout}
        try:
            return await self._send(device, method, path, **call)
        except HubError as exc:
            if exc.code != "unknown_device" or content is not None:
                raise
        await self.hello(device)
        return await self._send(device, method, path, **call)

    async def _send(
        self,
        device: Device,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: httpx.Timeout | None = None,
        **kwargs: Any,
    ) -> Any:
        url = f"http://{device.ip}:{device.http_port}{API}{path}"
        options = {key: value for key, value in kwargs.items() if value is not None}
        if timeout is not None:
            options["timeout"] = timeout
        try:
            response = await self._http.request(method, url, headers={**self.headers(), **(headers or {})}, **options)
        except httpx.TimeoutException as exc:
            raise PeerUnavailableError(f"{device.name} did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise PeerUnavailableError(f"{device.name} could not be reached.") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise PeerUnavailableError(f"{device.name} gave an unreadable answer.") from exc
        if response.is_success:
            return data
        error = data.get("error", {}) if isinstance(data, dict) else {}
        message = str(error.get("message") or f"{device.name} refused the request.")
        raise HubError(message[:300], code=str(error.get("code") or "peer_error")[:60], status_code=response.status_code)
