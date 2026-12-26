// REST client. The browser sends the access cookie by itself.

export class ApiError extends Error {
  constructor(message, code, status) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

// Short texts for errors people actually meet. Anything else keeps the hub's own message.
const MESSAGES = {
  cs2_not_running: "CS2 is not open. Start it and make your room first.",
  wrong_password: "Wrong room password.",
  session_not_found: "This room no longer exists.",
  session_full: "The room is full.",
  session_exists: "You already host a room. Close it first.",
  too_many_requests: "Too many attempts. Wait a minute.",
  peer_unavailable: "The host PC did not answer.",
  device_not_found: "That PC is no longer on the network.",
  cs2_client_missing: "CS2 is not installed through Steam on this PC.",
  cs2_server_missing: "CS2 was not found on this PC.",
  server_not_ready: "The game is not ready yet.",
  network_offline: "This PC is not connected to a network.",
  port_conflict: "All game ports are in use.",
  invalid_address: "Enter a local IP such as 192.168.1.20.",
  invalid_directory: "This folder cannot be used.",
  too_many_files: "Too many files. Send the folder instead.",
  dialog_open: "A file dialog is already open.",
};

export async function api(method, path, body) {
  let response;
  try {
    response = await fetch(`/api/v1${path}`, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("The app is not responding.", "offline", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const error = data?.error ?? {};
    throw new ApiError(MESSAGES[error.code] ?? error.message ?? "The request failed.", error.code ?? "unknown", response.status);
  }
  return data;
}
