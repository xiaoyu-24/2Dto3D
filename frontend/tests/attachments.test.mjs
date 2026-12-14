import assert from 'node:assert/strict';
import test from 'node:test';
import { extractPastedAttachmentFiles, isSupportedDrawing } from '../src/attachmentClipboard.ts';

function fakeClipboard({ files = [], items = [], plainText = '' } = {}) {
  return {
    files,
    items,
    getData(type) {
      return type === 'text/plain' ? plainText : '';
    },
  };
}

function fakeFile(name, type = 'image/png') {
  return { name, type, size: 128 };
}

test('extracts files from clipboard.files and falls back to clipboard.items', () => {
  const f1 = fakeFile('shot.png', 'image/png');
  assert.deepEqual(extractPastedAttachmentFiles(fakeClipboard({ files: [f1] }), { tagName: 'DIV' }), [f1]);

  const f2 = fakeFile('clip.png', 'image/png');
  const cb = fakeClipboard({
    files: [],
    items: [
      { kind: 'string', getAsFile: () => null },
      { kind: 'file', getAsFile: () => f2 },
    ],
  });
  assert.deepEqual(extractPastedAttachmentFiles(cb, { tagName: 'BODY' }), [f2]);
});

test('does not hijack mixed text+image clipboard (Excel/Word) when pasting into text inputs', () => {
  const img = fakeFile('excel_cell.png', 'image/png');
  const mixed = fakeClipboard({ files: [img], plainText: 'M08A04-08-009' });

  assert.deepEqual(extractPastedAttachmentFiles(mixed, { tagName: 'TEXTAREA' }), []);
  assert.deepEqual(extractPastedAttachmentFiles(mixed, { tagName: 'INPUT', type: 'text' }), []);
  assert.deepEqual(extractPastedAttachmentFiles(mixed, { tagName: 'DIV', isContentEditable: true }), []);
});

test('still allows pure screenshot paste inside text inputs and mixed paste outside text inputs', () => {
  const shot = fakeFile('image.png', 'image/png');
  const pureShot = fakeClipboard({ files: [shot], plainText: '' });
  assert.deepEqual(extractPastedAttachmentFiles(pureShot, { tagName: 'TEXTAREA' }), [shot]);
  assert.deepEqual(extractPastedAttachmentFiles(pureShot, { tagName: 'INPUT', type: 'text' }), [shot]);

  const mixed = fakeClipboard({ files: [shot], plainText: '表格文字' });
  assert.deepEqual(extractPastedAttachmentFiles(mixed, { tagName: 'DIV' }), [shot]);
  assert.deepEqual(extractPastedAttachmentFiles(mixed, { tagName: 'INPUT', type: 'checkbox' }), [shot]);
});

test('validates supported attachment formats including extensionless image MIME', () => {
  assert.equal(isSupportedDrawing(fakeFile('spec.pdf', 'application/pdf')), true);
  assert.equal(isSupportedDrawing(fakeFile('', 'image/png')), true);
  assert.equal(isSupportedDrawing(fakeFile('photo.webp', '')), true);
  assert.equal(isSupportedDrawing(fakeFile('notes.txt', 'text/plain')), false);
});
