/* Pure Local ISO/IEC 18004 QR Code SVG Generator (Zero External Requests, Byte Mode ECC-M, Versions 1-10) */
(() => {
  "use strict";

  // Galois Field GF(256) tables with primitive polynomial 0x11d
  const EXP = new Uint8Array(512);
  const LOG = new Uint8Array(256);
  {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      EXP[i] = x;
      LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
  }

  function gfMul(a, b) {
    return a === 0 || b === 0 ? 0 : EXP[LOG[a] + LOG[b]];
  }

  function rsGeneratorPoly(degree) {
    let poly = [1];
    for (let i = 0; i < degree; i++) {
      const next = new Array(poly.length + 1).fill(0);
      const factor = EXP[i];
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], factor);
      }
      poly = next;
    }
    return poly;
  }

  function rsRemainder(data, ecLen) {
    const gen = rsGeneratorPoly(ecLen);
    const res = new Uint8Array(ecLen);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ res[0];
      for (let j = 0; j < ecLen - 1; j++) res[j] = res[j + 1];
      res[ecLen - 1] = 0;
      if (factor !== 0) {
        for (let j = 0; j < ecLen; j++) {
          res[j] ^= gfMul(gen[j + 1], factor);
        }
      }
    }
    return res;
  }

  // Version specs for ECC Level M (versions 1..10):
  // [ver, totalDataCodewords, ecPerBlock, blocksGroup1, dataPerBlock1, blocksGroup2, dataPerBlock2, alignCoords]
  const VER_SPECS_M = [
    [1, 16, 10, 1, 16, 0, 0, []],
    [2, 28, 16, 1, 28, 0, 0, [6, 18]],
    [3, 44, 26, 1, 44, 0, 0, [6, 22]],
    [4, 64, 18, 2, 32, 0, 0, [6, 26]],
    [5, 86, 24, 2, 43, 0, 0, [6, 30]],
    [6, 108, 16, 4, 27, 0, 0, [6, 34]],
    [7, 124, 18, 4, 31, 0, 0, [6, 22, 38]],
    [8, 154, 22, 2, 38, 2, 39, [6, 24, 42]],
    [9, 182, 22, 3, 36, 2, 37, [6, 26, 46]],
    [10, 216, 26, 4, 43, 1, 44, [6, 28, 50]],
  ];

  // 18-bit version info for versions 7..10
  const VERSION_INFO_BITS = {
    7: 0x07c94,
    8: 0x085bc,
    9: 0x09a99,
    10: 0x0a4d3,
  };

  // Precomputed 15-bit format info for ECC-M (indicator 00) and masks 0..7, XORed with 0x5412
  const FORMAT_INFO_M = [
    0x5412, 0x5125, 0x5e7c, 0x5b4b, 0x45f9, 0x40ce, 0x4f97, 0x4aa0,
  ];

  function utf8Bytes(str) {
    if (typeof TextEncoder !== "undefined") {
      return Array.from(new TextEncoder().encode(str));
    }
    const enc = unescape(encodeURIComponent(str));
    const out = [];
    for (let i = 0; i < enc.length; i++) out.push(enc.charCodeAt(i));
    return out;
  }

  function pickVersion(byteLen) {
    for (const sp of VER_SPECS_M) {
      const ver = sp[0];
      const totalData = sp[1];
      const countBits = ver <= 9 ? 8 : 16;
      const neededBits = 4 + countBits + byteLen * 8;
      if (neededBits <= totalData * 8) return sp;
    }
    return null;
  }

  function buildCodewords(bytes, spec) {
    const [ver, totalData, ecPerBlock, g1Count, g1Data, g2Count, g2Data] = spec;
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };
    // Byte mode indicator 0100
    pushBits(0b0100, 4);
    pushBits(bytes.length, ver <= 9 ? 8 : 16);
    for (const b of bytes) pushBits(b, 8);
    // Terminator (up to 4 zeros)
    const capBits = totalData * 8;
    const term = Math.min(4, capBits - bits.length);
    for (let i = 0; i < term; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);

    const dataCodewords = [];
    for (let i = 0; i < bits.length; i += 8) {
      let b = 0;
      for (let j = 0; j < 8; j++) b = (b << 1) | bits[i + j];
      dataCodewords.push(b);
    }
    const padBytes = [0xec, 0x11];
    let pIdx = 0;
    while (dataCodewords.length < totalData) {
      dataCodewords.push(padBytes[pIdx & 1]);
      pIdx++;
    }

    const blocks = [];
    const ecs = [];
    let offset = 0;
    for (let i = 0; i < g1Count; i++) {
      const blk = dataCodewords.slice(offset, offset + g1Data);
      offset += g1Data;
      blocks.push(blk);
      ecs.push(rsRemainder(blk, ecPerBlock));
    }
    for (let i = 0; i < g2Count; i++) {
      const blk = dataCodewords.slice(offset, offset + g2Data);
      offset += g2Data;
      blocks.push(blk);
      ecs.push(rsRemainder(blk, ecPerBlock));
    }

    const out = [];
    const maxDataLen = Math.max(g1Data, g2Data);
    for (let i = 0; i < maxDataLen; i++) {
      for (let b = 0; b < blocks.length; b++) {
        if (i < blocks[b].length) out.push(blocks[b][i]);
      }
    }
    for (let i = 0; i < ecPerBlock; i++) {
      for (let b = 0; b < ecs.length; b++) {
        out.push(ecs[b][i]);
      }
    }
    return out;
  }

  function buildMatrix(text) {
    const bytes = utf8Bytes(String(text || ""));
    const spec = pickVersion(bytes.length);
    if (!spec) return null;
    const [ver, , , , , , , alignCoords] = spec;
    const size = ver * 4 + 17;
    const mod = Array.from({ length: size }, () => new Uint8Array(size));
    const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

    const setFunc = (r, c, dark) => {
      if (r < 0 || c < 0 || r >= size || c >= size) return;
      mod[r][c] = dark ? 1 : 0;
      isFunc[r][c] = 1;
    };

    const drawFinder = (tr, tc) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = tr + dr;
          const c = tc + dc;
          if (r < 0 || c < 0 || r >= size || c >= size) continue;
          const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const dark =
            inBox &&
            (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setFunc(r, c, dark);
        }
      }
    };

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Alignment patterns
    for (let i = 0; i < alignCoords.length; i++) {
      for (let j = 0; j < alignCoords.length; j++) {
        const cr = alignCoords[i];
        const cc = alignCoords[j];
        if (isFunc[cr][cc]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
            setFunc(cr + dr, cc + dc, dark);
          }
        }
      }
    }

    // Reserve format areas + dark module
    for (let i = 0; i <= 8; i++) {
      if (i !== 6) {
        setFunc(8, i, false);
        setFunc(i, 8, false);
      }
    }
    for (let i = 0; i < 8; i++) {
      setFunc(8, size - 1 - i, false);
      setFunc(size - 1 - i, 8, false);
    }
    setFunc(size - 8, 8, true);

    // Version info for v >= 7
    if (ver >= 7 && VERSION_INFO_BITS[ver]) {
      const vbits = VERSION_INFO_BITS[ver];
      for (let i = 0; i < 18; i++) {
        const bit = ((vbits >>> i) & 1) === 1;
        const a = Math.floor(i / 3);
        const b = size - 11 + (i % 3);
        setFunc(a, b, bit);
        setFunc(b, a, bit);
      }
    }

    // Place data bits in zigzag columns
    const codewords = buildCodewords(bytes, spec);
    const totalBits = codewords.length * 8;
    let bitIdx = 0;
    let upward = true;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let step = 0; step < size; step++) {
        const r = upward ? size - 1 - step : step;
        for (let dx = 0; dx < 2; dx++) {
          const c = right - dx;
          if (!isFunc[r][c]) {
            let dark = 0;
            if (bitIdx < totalBits) {
              dark = (codewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
              bitIdx++;
            }
            mod[r][c] = dark;
          }
        }
      }
      upward = !upward;
    }

    // Evaluate masks 0..7 and choose lowest penalty
    const maskPred = [
      (r, c) => (r + c) % 2 === 0,
      (r, _c) => r % 2 === 0,
      (_r, c) => c % 3 === 0,
      (r, c) => (r + c) % 3 === 0,
      (r, c) => (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0,
      (r, c) => ((r * c) % 2) + ((r * c) % 3) === 0,
      (r, c) => (((r * c) % 2) + ((r * c) % 3)) % 2 === 0,
      (r, c) => (((r + c) % 2) + ((r * c) % 3)) % 2 === 0,
    ];

    const writeFormat = (grid, maskId) => {
      const fbits = FORMAT_INFO_M[maskId];
      for (let i = 0; i <= 5; i++) grid[8][i] = (fbits >>> (14 - i)) & 1;
      grid[8][7] = (fbits >>> 8) & 1;
      grid[8][8] = (fbits >>> 7) & 1;
      grid[7][8] = (fbits >>> 6) & 1;
      for (let i = 0; i <= 5; i++) grid[5 - i][8] = (fbits >>> (5 - i)) & 1;
      for (let i = 0; i < 8; i++) grid[8][size - 1 - i] = (fbits >>> i) & 1;
      for (let i = 0; i < 7; i++) grid[size - 1 - i][8] = (fbits >>> (14 - i)) & 1;
    };

    const scoreGrid = (grid) => {
      let pen = 0;
      for (let r = 0; r < size; r++) {
        let run = 1;
        for (let c = 1; c < size; c++) {
          if (grid[r][c] === grid[r][c - 1]) {
            run++;
            if (run === 5) pen += 3;
            else if (run > 5) pen += 1;
          } else run = 1;
        }
      }
      for (let c = 0; c < size; c++) {
        let run = 1;
        for (let r = 1; r < size; r++) {
          if (grid[r][c] === grid[r - 1][c]) {
            run++;
            if (run === 5) pen += 3;
            else if (run > 5) pen += 1;
          } else run = 1;
        }
      }
      for (let r = 0; r < size - 1; r++) {
        for (let c = 0; c < size - 1; c++) {
          const v = grid[r][c];
          if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) pen += 3;
        }
      }
      return pen;
    };

    let bestGrid = null;
    let bestPen = Infinity;
    for (let m = 0; m < 8; m++) {
      const g = mod.map((row) => new Uint8Array(row));
      const fn = maskPred[m];
      for (let r = 0; r < size; r++) {
        for (let c = 0; c < size; c++) {
          if (!isFunc[r][c] && fn(r, c)) g[r][c] ^= 1;
        }
      }
      writeFormat(g, m);
      const p = scoreGrid(g);
      if (p < bestPen) {
        bestPen = p;
        bestGrid = g;
      }
    }
    return { size, grid: bestGrid };
  }

  function renderQrSvg(text, pxSize = 200) {
    const res = buildMatrix(text);
    if (!res || !res.grid) return "";
    const { size, grid } = res;
    const quiet = 3;
    const full = size + quiet * 2;
    const paths = [];
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        if (grid[r][c]) {
          paths.push(`M${c + quiet},${r + quiet}h1v1h-1z`);
        }
      }
    }
    const ariaLbl = window.UniTableI18n ? window.UniTableI18n.t("微信绑定二维码", "WeChat Bind QR Code") : "微信绑定二维码";
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${full} ${full}" width="${pxSize}" height="${pxSize}" shape-rendering="crispEdges" role="img" aria-label="${ariaLbl}"><rect width="${full}" height="${full}" fill="#ffffff"/><path d="${paths.join("")}" fill="#111111"/></svg>`;
  }

  window.UniTableQrLocal = { buildMatrix, renderQrSvg };
})();
