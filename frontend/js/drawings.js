// The filled glyphs of the dock and the boxes, and the line drawing that heads each page.
// A part is only lit when it stands for something true, for example a PC that is really online.

const SVG = "http://www.w3.org/2000/svg";

function svg(name, viewBox, parts) {
  const root = document.createElementNS(SVG, "svg");
  root.setAttribute("class", name);
  root.setAttribute("viewBox", viewBox);
  root.setAttribute("aria-hidden", "true");
  for (const [kind, d] of parts) {
    const path = document.createElementNS(SVG, "path");
    if (kind) path.setAttribute("class", kind);
    path.setAttribute("d", d);
    root.append(path);
  }
  return root;
}

/* Filled shapes on a 24px grid. `cut` lines take the colour of what lies behind. */
const GLYPHS = {
  connect: [["", "M5.6 4.5h12.8A2.6 2.6 0 0 1 21 7.1v6.8a2.6 2.6 0 0 1-2.6 2.6H5.6A2.6 2.6 0 0 1 3 13.9V7.1a2.6 2.6 0 0 1 2.6-2.6z"], ["line", "M12 16.5v3m-3.5.3h7"], ["cut", "M8.6 10.6h6.6M12.9 8l2.6 2.6-2.6 2.6"]],
  host: [["", "M12.6 2.6c.5 3.6 6.4 5.6 6.4 11.3a7 7 0 0 1-14 0c0-2.9 1.6-4.7 2.7-6.4.5 1.2 1.1 1.9 1.9 2.4 1.7-1.9 2.6-4.2 3-7.3z"], ["cut", "M12 13.4c1.4 1.2 2.1 2.1 2.1 3.3a2.1 2.1 0 0 1-4.2 0c0-1.2.7-2.1 2.1-3.3z"]],
  files: [["", "M3 7.2a2.4 2.4 0 0 1 2.4-2.4h3.5c.7 0 1.3.3 1.8.8l1.2 1.4h6.7A2.4 2.4 0 0 1 21 9.4v7.8a2.4 2.4 0 0 1-2.4 2.4H5.4A2.4 2.4 0 0 1 3 17.2z"], ["cut", "M12 16.4v-5m-2.4 2.2 2.4-2.4 2.4 2.4"]],
  settings: [["line", "M4 7h16M4 17h16"], ["", "M15.5 3.7a3.3 3.3 0 1 0 .1 0zM8.5 13.7a3.3 3.3 0 1 0 .1 0z"], ["cut", "M15.5 7h.01M8.5 17h.01"]],
  api: [["", "M7 8.4h10v3.2a5 5 0 0 1-10 0z"], ["line", "M9.4 8V4M14.6 8V4M12 16.6V20"]],
  cs2: [["", "M12 5a7 7 0 1 0 .1 0z"], ["line", "M12 2.6v3M12 18.4v3M2.6 12h3M18.4 12h3"], ["cut", "M12 9v6M9 12h6"]],
  network: [["", "M9.4 3h5.2A1.4 1.4 0 0 1 16 4.4v3.2A1.4 1.4 0 0 1 14.6 9H9.4A1.4 1.4 0 0 1 8 7.600V4.4A1.4 1.4 0 0 1 9.40 3zM4 15.500h4.200A1.30 1.30 0 0 1 9.50 16.800v2.900A1.30 1.30 0 0 1 8.20 21H4a1.30 1.30 0 0 1-1.300-1.300v-2.900A1.30 1.30 0 0 1 4 15.500zM15.80 15.500H20a1.30 1.30 0 0 1 1.30 1.300v2.900A1.30 1.30 0 0 1 20 21h-4.200a1.30 1.30 0 0 1-1.300-1.300v-2.900a1.30 1.30 0 0 1 1.300-1.300z"], ["line", "M12 9v3.300M6.10 15.500v-3.200h11.800v3.200"]],
  help: [["", "M12 3a9 9 0 1 0 .1 0z"], ["cut", "M9.60 9.700a2.50 2.50 0 1 1 3.70 2.200c-.9.5-1.30 1-1.30 1.900M12 16.800h.01"]],
};
export const glyph = (name) => svg("glyph", "0 0 24 24", GLYPHS[name]);

const FLOOR = ["floor", "M0 226H580M40 231H540M100 236H480"];
const monitor = (x, y, w, tall, on) => [
  ["solid", `M${x} ${y}h${w}v${tall}h${-w}z`],
  [on, `M${x + 6} ${y + 6}h${w - 12}v${tall - 18}h${12 - w}z`],
  ["", `M${x + w / 2 - 7} ${y + tall}v14M${x + w / 2 + 7} ${y + tall}v14M${x + w / 2 - 20} ${y + tall + 14}h40`],
];
const desk = (x, w, y) => [["pale", `M${x} ${y}h${w}v8h${-w}z`], ["solid", `M${x + 10} ${y + 8}h7V226h-7zM${x + w - 17} ${y + 8}h7V226h-7z`]];
const tower = (x, y, on) => [["deep", `M${x} ${y}h34v62h-34z`], ["faint", `M${x + 7} ${y + 10}h20M${x + 7} ${y + 17}h20M${x + 7} ${y + 24}h20`], [on, `M${x + 13} ${y + 44}a4 4 0 1 0 8 0a4 4 0 1 0-8 0`]];

const SCENES = {
  /** PCs around the router. `on` of them are lit. */
  connect: ({ on = 0 }) => [FLOOR,
    ...desk(12, 170, 158), ...monitor(40, 70, 112, 74, "blue"),
    ...desk(398, 170, 158), ...monitor(426, 70, 112, 74, on > 0 ? "amber" : "off"),
    ["pale", "M236 176H344V200H236z"], ["", "M248 200V206M332 200V206M252 176 244 120M328 176 336 120"], [on > 0 ? "amber" : "blue", "M250 186h6v5h-6zM264 186h6v5h-6zM278 186h6v5h-6z"], ["faint", "M296 188H332"],
    ["blue bare", "M262 104Q290 78 318 104M248 90Q290 50 332 90"], [on > 0 ? "amber bare" : "faint", "M234 76Q290 22 346 76"], ["", "M290 122a3 3 0 1 0 .1 0"],
    ["dash", "M164 104Q200 104 228 150M416 104Q380 104 352 150"], ["", "M219 145l9 6 1-11M361 145l-9 6-1-11"]],
  /** The hearth: its fire burns while a room is open, and the seats of those who joined are lit. */
  host: ({ open = false, guests = 0 }) => [FLOOR,
    ["pale", "M172 40H408V56H172z"], ["solid", "M186 56H394V226H186z"], ["deep", "M224 226V132A66 56 0 0 1 356 132V226z"],
    ["faint", "M186 84H232M186 112H226M186 140H224M186 168H224M186 196H224M348 84H394M354 112H394M356 140H394M356 168H394M356 196H394M206 56V84M374 56V84M206 112V140M374 112V140M206 168V196M374 168V196M250 56V76M290 56V76M330 56V76"],
    [open ? "amber" : "off", "M290 112C296 142 326 150 326 184A36 30 0 0 1 254 184C254 164 272 160 274 142C282 146 286 152 286 158C292 146 293 130 290 112z"],
    [open ? "blue" : "off", "M290 164C294 176 304 180 304 192A14 13 0 0 1 276 192C276 182 287 178 290 164z"],
    ["solid", "M244 210H336V220H244zM252 200l78 14-2 8-78-14z"],
    ...desk(8, 128, 170), ...monitor(28, 104, 88, 54, open ? "blue" : "off"), ...tower(144, 164, open ? "amber" : "off"),
    ...desk(444, 128, 170), ...monitor(464, 104, 88, 54, guests > 0 ? "amber" : "off")],
  /** A sheet on its way from one PC to the other. */
  files: ({ on = 0, moving = false }) => [FLOOR,
    ...desk(12, 170, 158), ...monitor(40, 70, 112, 74, "blue"), ...desk(398, 170, 158), ...monitor(426, 70, 112, 74, on > 0 ? "amber" : "off"),
    ["dash", "M170 92Q220 40 256 52M326 60Q372 52 410 92"], ["", "M399 88l11 5-1-12"],
    ["solid", "M262 38H306L324 56V132H262z"], ["", "M306 38V56H324"], ["faint", "M274 74H312M274 86H312M274 98H300"],
    [moving ? "amber" : "off", "M283 118l8 8 16-17"]],
  /** The switch board. */
  settings: () => [FLOOR,
    ["solid", "M160 22Q160 14 168 14H412Q420 14 420 22V196Q420 204 412 204H168Q160 204 160 196z"], ["pale", "M226 204H354V226H226z"], ["faint", "M160 60H420M160 108H420M160 156H420M176 36H196M206 36H264M226 215H354"],
    ["", "M184 80H290M184 128H270M184 176H304"], ["faint", "M184 92H256M184 140H286M184 188H262"],
    ["amber", "M352 73h34a11 11 0 0 1 0 22h-34a11 11 0 0 1 0-22z"], ["blue", "M352 121h34a11 11 0 0 1 0 22h-34a11 11 0 0 1 0-22z"], ["off", "M352 169h34a11 11 0 0 1 0 22h-34a11 11 0 0 1 0-22z"],
    ["pale", "M379 84a7 7 0 1 0 14 0a7 7 0 1 0-14 0M379 132a7 7 0 1 0 14 0a7 7 0 1 0-14 0M345 180a7 7 0 1 0 14 0a7 7 0 1 0-14 0"]],
};
export const scene = (name, facts = {}) => svg("drawing", "0 0 580 240", SCENES[name](facts));
