// Any picture works: types the server does not store (AVIF, GIF, BMP, HEIC where the browser can open it...) and
// pictures over 5 MB are turned into a JPG here, in the browser, before they are uploaded.
(function () {
  const STORED = ["image/jpeg", "image/png", "image/webp"], MAX = 5 * 1024 * 1024, MAX_SIDE = 2400;

  async function open(file) {
    try { return await createImageBitmap(file); } catch { /* some types only open through <img> */ }
    const url = URL.createObjectURL(file), img = new Image();
    try { img.src = url; await img.decode(); return img; }
    catch { throw new Error(`"${file.name}" could not be opened as a picture. Please save it as JPG or PNG and try again.`); }
    finally { URL.revokeObjectURL(url); }
  }

  async function toJpg(file) {
    const img = await open(file);
    const w = img.naturalWidth || img.width, h = img.naturalHeight || img.height;
    const c = document.createElement("canvas"), g = c.getContext("2d");
    let k = Math.min(1, MAX_SIDE / Math.max(w, h)), blob = null;
    for (let i = 0; i < 5; i++, k *= 0.7) {
      c.width = Math.max(1, Math.round(w * k)); c.height = Math.max(1, Math.round(h * k));
      g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height);  // see-through parts become white, not black
      g.drawImage(img, 0, 0, c.width, c.height);
      blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.9));
      if (blob && blob.size <= MAX) break;
    }
    if (img.close) img.close();
    if (!blob || blob.size > MAX) throw new Error(`"${file.name}" is too large. Please choose a smaller picture.`);
    return new File([blob], file.name.replace(/\.[^.]*$/, "") + ".jpg", { type: "image/jpeg" });
  }

  window.FRSPicture = {
    accept: "image/*,.avif,.heic,.heif",  // for the file chooser
    // Returns a file the server accepts, or throws an Error that says what to do.
    async ready(file, allowPdf) {
      if (file.type === "application/pdf") {
        if (!allowPdf) throw new Error(`"${file.name}" is a PDF. Please choose a picture here.`);
        if (file.size > MAX) throw new Error(`"${file.name}" is ${(file.size / 1048576).toFixed(1)} MB. The limit for a PDF is 5 MB.`);
        return file;
      }
      if (STORED.includes(file.type) && file.size <= MAX) return file;
      if (!file.type.startsWith("image/") && !/\.(avif|heic|heif|bmp|gif|tiff?|jfif|ico)$/i.test(file.name))
        throw new Error(`"${file.name}" isn't allowed here. Please choose a picture${allowPdf ? " or a PDF" : ""}.`);
      return toJpg(file);
    },
  };
})();
