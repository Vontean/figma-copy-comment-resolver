/**
 * Restore fonts after copy writeback in a Figma Plugin API context.
 *
 * This file has two uses:
 *
 * - The `restoreFonts` function is the reusable core. An agent can inline it
 *   in another Figma Plugin API call when that runtime is sufficient.
 * - When loaded through `manifest.json`, this file is
 *   the main file of the bundled Figma Desktop development plugin. The UI
 *   sends a manifest and receives a batch result.
 *
 * The host supplies a manifest captured before writeback and calls:
 *
 *   const result = await restoreFonts(manifest)
 *   return result
 *
 * Manifest shape:
 * {
 *   version: 1,
 *   entries: [{
 *     nodeId: string,
 *     originalCharacters?: string,
 *     expectedCharacters?: string,
 *     restoreMode?: 'whole' | 'ranges' | 'matchText',
 *     originalSegments: [{
 *       start: number,
 *       end: number,
 *       characters?: string,
 *       text?: string,
 *       fontName: { family: string, style: string }
 *     }],
 *     restoreRanges?: [{
 *       start: number,
 *       end: number,
 *       fontName: { family: string, style: string }
 *     }]
 *   }]
 * }
 *
 * `whole` applies the only original font to the node's current text. This is
 * the normal case when copy changes the text length. `ranges` uses ranges
 * captured after writeback. `matchText` finds each original segment's text in
 * the current node and is useful when unchanged fragments remain.
 */

function fontKey(fontName) {
  return `${fontName.family}\u0000${fontName.style}`;
}

function sameFont(left, right) {
  return left && right && left.family === right.family && left.style === right.style;
}

/**
 * Capture the font segments that must survive a later copy writeback.
 *
 * The caller should add `expectedCharacters` after writing the new copy. A
 * single-font text node can then be restored with `whole`; mixed-font nodes
 * default to `matchText` and may instead receive `restoreRanges` when the
 * written copy preserves explicit ranges.
 */
async function captureFontManifest(nodeIds) {
  if (!Array.isArray(nodeIds) || nodeIds.length === 0) {
    throw new Error('nodeIds must be a non-empty array');
  }

  const entries = [];
  for (const nodeId of nodeIds) {
    const node = await figma.getNodeByIdAsync(nodeId);
    if (!node || node.type !== 'TEXT') {
      throw new Error(`node ${nodeId} is missing or is not a TEXT node`);
    }

    const originalSegments = node.getStyledTextSegments(['fontName']).map((segment) => ({
      start: segment.start,
      end: segment.end,
      characters: segment.characters,
      fontName: segment.fontName,
    }));
    if (originalSegments.length === 0) {
      throw new Error(`node ${nodeId} has no readable font segments`);
    }

    entries.push({
      nodeId,
      originalCharacters: node.characters,
      restoreMode: originalSegments.length === 1 ? 'whole' : 'matchText',
      originalSegments,
    });
  }

  return { version: 1, entries };
}

function segmentText(segment) {
  return segment.text ?? segment.characters ?? '';
}

function getOriginalSegments(entry) {
  if (!Array.isArray(entry.originalSegments) || entry.originalSegments.length === 0) {
    throw new Error(`entry ${entry.nodeId} has no originalSegments`);
  }
  return entry.originalSegments;
}

function resolveRanges(node, entry) {
  const currentLength = node.characters.length;
  const segments = getOriginalSegments(entry);
  const mode = entry.restoreMode || (segments.length === 1 ? 'whole' : 'matchText');

  if (currentLength === 0) return [];

  if (mode === 'whole') {
    if (segments.length !== 1) {
      throw new Error(`entry ${entry.nodeId} restoreMode=whole requires one original segment`);
    }
    return [{ start: 0, end: currentLength, fontName: segments[0].fontName }];
  }

  if (mode === 'ranges') {
    if (!Array.isArray(entry.restoreRanges) || entry.restoreRanges.length === 0) {
      throw new Error(`entry ${entry.nodeId} restoreMode=ranges requires restoreRanges`);
    }
    return entry.restoreRanges.map((range) => ({
      start: range.start,
      end: range.end,
      fontName: range.fontName,
    }));
  }

  if (mode === 'matchText') {
    const ranges = [];
    let searchFrom = 0;
    for (const segment of segments) {
      const text = segmentText(segment);
      if (!text) continue;
      const start = node.characters.indexOf(text, searchFrom);
      if (start < 0) {
        throw new Error(`entry ${entry.nodeId} cannot match original text segment: ${text}`);
      }
      const end = start + text.length;
      ranges.push({ start, end, fontName: segment.fontName });
      searchFrom = end;
    }
    if (ranges.length === 0) {
      throw new Error(`entry ${entry.nodeId} has no matchable original text segments`);
    }
    return ranges;
  }

  throw new Error(`entry ${entry.nodeId} has unsupported restoreMode: ${mode}`);
}

function validateRanges(node, ranges) {
  for (const range of ranges) {
    if (!Number.isInteger(range.start) || !Number.isInteger(range.end)) {
      throw new Error(`invalid range for ${node.id}`);
    }
    if (range.start < 0 || range.end <= range.start || range.end > node.characters.length) {
      throw new Error(`range is outside current text for ${node.id}`);
    }
    if (!range.fontName || !range.fontName.family || !range.fontName.style) {
      throw new Error(`range has no valid fontName for ${node.id}`);
    }
  }
}

async function loadFonts(fontNames) {
  for (const fontName of fontNames) {
    await figma.loadFontAsync(fontName);
  }
}

function verifyRanges(node, ranges) {
  const mismatches = [];
  for (const range of ranges) {
    const observed = node.getRangeAllFontNames(range.start, range.end);
    if (observed.some((fontName) => !sameFont(fontName, range.fontName))) {
      mismatches.push({
        start: range.start,
        end: range.end,
        expected: range.fontName,
        observed,
      });
    }
  }
  return mismatches;
}

async function restoreFonts(manifest) {
  if (!manifest || manifest.version !== 1 || !Array.isArray(manifest.entries)) {
    throw new Error('font restore manifest must have version 1 and an entries array');
  }

  const results = [];
  for (const entry of manifest.entries) {
    const result = { nodeId: entry.nodeId };
    try {
      const node = await figma.getNodeByIdAsync(entry.nodeId);
      if (!node || node.type !== 'TEXT') {
        results.push({ ...result, status: 'node_not_found_or_not_text' });
        continue;
      }
      if (entry.expectedCharacters !== undefined && node.characters !== entry.expectedCharacters) {
        results.push({
          ...result,
          status: 'text_changed',
          expectedCharacters: entry.expectedCharacters,
          actualCharacters: node.characters,
        });
        continue;
      }

      const ranges = resolveRanges(node, entry);
      validateRanges(node, ranges);
      const fonts = [...new Map(ranges.map((range) => [fontKey(range.fontName), range.fontName])).values()];
      try {
        await loadFonts(fonts);
      } catch (error) {
        results.push({
          ...result,
          status: 'font_unavailable',
          fonts,
          error: String(error).slice(0, 300),
        });
        continue;
      }

      for (const range of ranges) {
        node.setRangeFontName(range.start, range.end, range.fontName);
      }
      const mismatches = verifyRanges(node, ranges);
      results.push({
        ...result,
        status: mismatches.length === 0 ? 'restored' : 'verification_failed',
        ranges,
        mismatches,
      });
    } catch (error) {
      results.push({ ...result, status: 'error', error: String(error).slice(0, 300) });
    }
  }

  const counts = results.reduce((summary, item) => {
    summary[item.status] = (summary[item.status] || 0) + 1;
    return summary;
  }, {});
  return {
    version: 1,
    ok: results.length > 0 && results.every((item) => item.status === 'restored'),
    counts,
    results,
  };
}

function errorMessage(error) {
  return String(error && error.message ? error.message : error).slice(0, 500);
}

function startFontRestorePlugin() {
  figma.showUI(__html__, { width: 560, height: 640 });
  figma.ui.onmessage = async (message) => {
    if (!message || message.type !== 'restore') return;

    try {
      const manifest = JSON.parse(message.manifestText);
      const result = await restoreFonts(manifest);
      figma.ui.postMessage({ type: 'result', result });
    } catch (error) {
      figma.ui.postMessage({ type: 'error', error: errorMessage(error) });
    }
  };
}

// `__html__` exists only when Figma loads this file as the bundled plugin.
// Keeping this guard lets the same file remain usable as a host-inlined core.
if (typeof figma !== 'undefined' && typeof __html__ !== 'undefined') {
  startFontRestorePlugin();
}
