/** Import pasted images and videos without intercepting ordinary text paste. */
export function listenForMediaPaste(importFiles: (files: File[]) => void) {
  function onPaste(event: ClipboardEvent) {
    const files: File[] = [];
    for (const item of Array.from(event.clipboardData?.items || [])) {
      if (item.kind !== 'file' || !(item.type.startsWith('image/') || item.type.startsWith('video/'))) continue;
      const file = item.getAsFile();
      if (!file) continue;

      const ext = item.type.split('/')[1]?.replace('jpeg', 'jpg') || 'png';
      files.push(file.name && file.name !== 'image.png'
        ? file
        : new File([file], `wechat_paste_${Date.now()}.${ext}`, { type: file.type }));
    }
    if (files.length > 0) {
      event.preventDefault();
      importFiles(files);
    }
  }
  window.addEventListener('paste', onPaste);
  return () => window.removeEventListener('paste', onPaste);
}
