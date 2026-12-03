/**
 * Generate every app icon from one picture: the ceres emblem.
 *
 * The launcher exe and the browser tab share a single design so the app looks
 * like one product wherever it shows up: the white emblem
 * (`assets/brand/ceres-emblem.png`, transparent, square) on the app's
 * near-black background, corners rounded.
 *
 *   node scripts/gen-icons.mjs        (npm run icons)
 *
 * Outputs:
 *   tools/launcher/app.ico   16/32/48/256 - exe + tray icon
 *   app/favicon.ico          16/32/48     - browser tab (Next App Router picks
 *                                           this up automatically)
 *   app/icon.png             512          - high-dpi / PWA, boot screen
 *   app/apple-icon.png       180          - iOS home screen
 *
 * Scaling uses sharp, which Next installs with itself (no dependency of ours).
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { deflateSync } from "node:zlib";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const EMBLEM = join(ROOT, "assets/brand/ceres-emblem.png");

const BG = [10, 10, 10]; // the app's near-black
const CORNER = 4 / 32; // corner radius as a fraction of the icon
/** Share of the icon the emblem fills; small sizes get more so the head stays legible. */
const fillFor = (size) => (size <= 16 ? 1 : size <= 48 ? 0.94 : 0.86);

let sharp;
try {
  sharp = (await import("sharp")).default;
} catch {
  console.error("sharp is missing - run `npm install` (it comes with next).");
  process.exit(1);
}

/** Render the icon at `size` px. Returns RGBA rows, top row first. */
async function render(size) {
  const inner = Math.max(1, Math.round(size * fillFor(size)));
  const off = Math.floor((size - inner) / 2);
  const emblem = await sharp(EMBLEM)
    .resize(inner, inner, {
      kernel: "lanczos3",
      fit: "contain",
      background: { r: 0, g: 0, b: 0, alpha: 0 },
    })
    .ensureAlpha()
    .raw()
    .toBuffer();

  // Coverage of the rounded square, 4x4 supersampled so the corners stay smooth.
  const SS = 4;
  const r = CORNER * size;
  const cover = (x, y) => {
    let hit = 0;
    for (let dy = 0; dy < SS; dy++) {
      for (let dx = 0; dx < SS; dx++) {
        const px = x + (dx + 0.5) / SS;
        const py = y + (dy + 0.5) / SS;
        const cx = Math.min(px, size - px);
        const cy = Math.min(py, size - py);
        if (!(cx < r && cy < r && (r - cx) ** 2 + (r - cy) ** 2 > r * r)) hit++;
      }
    }
    return hit / (SS * SS);
  };

  const out = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const o = (y * size + x) * 4;
      const a = cover(x, y);
      if (a === 0) continue;
      let rgb = BG;
      const ex = x - off;
      const ey = y - off;
      if (ex >= 0 && ey >= 0 && ex < inner && ey < inner) {
        const i = (ey * inner + ex) * 4;
        const ea = emblem[i + 3] / 255; // emblem over the background
        rgb = [0, 1, 2].map((k) => emblem[i + k] * ea + BG[k] * (1 - ea));
      }
      out[o] = Math.round(rgb[0]);
      out[o + 1] = Math.round(rgb[1]);
      out[o + 2] = Math.round(rgb[2]);
      out[o + 3] = Math.round(a * 255);
    }
  }
  return out;
}

/* ── PNG ──────────────────────────────────────────────────────────────── */

const CRC_TABLE = (() => {
  const t = new Int32Array(256);
  for (let i = 0; i < 256; i++) {
    let c = i;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    t[i] = c;
  }
  return t;
})();

function crc32(buf) {
  let c = -1;
  for (const byte of buf) c = CRC_TABLE[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ -1) >>> 0;
}

function chunk(type, data) {
  const len = Buffer.alloc(4);
  len.writeUInt32BE(data.length);
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const crc = Buffer.alloc(4);
  crc.writeUInt32BE(crc32(body));
  return Buffer.concat([len, body, crc]);
}

function png(size, rgba) {
  const ihdr = Buffer.alloc(13);
  ihdr.writeUInt32BE(size, 0);
  ihdr.writeUInt32BE(size, 4);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  // Filter byte 0 per scanline - the images are tiny, filtering buys nothing.
  const raw = Buffer.alloc(size * (size * 4 + 1));
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0;
    Buffer.from(rgba.buffer, y * size * 4, size * 4).copy(raw, y * (size * 4 + 1) + 1);
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw, { level: 9 })),
    chunk("IEND", Buffer.alloc(0)),
  ]);
}

/* ── ICO ──────────────────────────────────────────────────────────────── */

/** One BMP (DIB) entry: bottom-up BGRA + an (unused, all-zero) AND mask. */
function dib(size, rgba) {
  const hdr = Buffer.alloc(40);
  hdr.writeUInt32LE(40, 0);
  hdr.writeInt32LE(size, 4);
  hdr.writeInt32LE(size * 2, 8); // height counts image + mask
  hdr.writeUInt16LE(1, 12);
  hdr.writeUInt16LE(32, 14);
  const px = Buffer.alloc(size * size * 4);
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      const i = ((size - 1 - y) * size + x) * 4; // flip vertically
      const o = (y * size + x) * 4;
      px[o] = rgba[i + 2];
      px[o + 1] = rgba[i + 1];
      px[o + 2] = rgba[i];
      px[o + 3] = rgba[i + 3];
    }
  }
  // AND mask: 1 bit per pixel, each row padded to a 4-byte boundary. Decoders that
  // check the DIB length (Next's image pipeline does) reject an unpadded mask.
  const maskStride = Math.ceil(size / 8 / 4) * 4;
  const mask = Buffer.alloc(maskStride * size);
  hdr.writeUInt32LE(px.length + mask.length, 20);
  return Buffer.concat([hdr, px, mask]);
}

async function ico(sizes) {
  const images = await Promise.all(
    sizes.map(async (s) => (s >= 256 ? png(s, await render(s)) : dib(s, await render(s))))
  );
  const dir = Buffer.alloc(6);
  dir.writeUInt16LE(1, 2);
  dir.writeUInt16LE(sizes.length, 4);

  let offset = 6 + sizes.length * 16;
  const entries = sizes.map((s, i) => {
    const e = Buffer.alloc(16);
    e[0] = s >= 256 ? 0 : s; // 0 means 256
    e[1] = s >= 256 ? 0 : s;
    e.writeUInt16LE(1, 4); // planes
    e.writeUInt16LE(32, 6); // bpp
    e.writeUInt32LE(images[i].length, 8);
    e.writeUInt32LE(offset, 12);
    offset += images[i].length;
    return e;
  });

  return Buffer.concat([dir, ...entries, ...images]);
}

/* ── write ────────────────────────────────────────────────────────────── */

const targets = [
  ["tools/launcher/app.ico", await ico([16, 32, 48, 256])],
  ["app/favicon.ico", await ico([16, 32, 48])],
  ["app/icon.png", png(512, await render(512))],
  ["app/apple-icon.png", png(180, await render(180))],
];

for (const [rel, buf] of targets) {
  const path = join(ROOT, rel);
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, buf);
  console.log(`wrote ${rel} (${buf.length.toLocaleString()} bytes)`);
}

console.log("\nRebuild the launcher to pick up the new exe icon: tools\\launcher\\build.bat");
