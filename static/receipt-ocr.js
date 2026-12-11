(() => {
  const base = location.origin + "/static/vendor/receipt-ocr/";
  const maxImageBytes = 5 * 1024 * 1024;

  window.readPaymentReceipt = async (image) => {
    if (!image || !["image/png", "image/jpeg"].includes(image.type) || image.size > maxImageBytes) {
      throw new Error("Choose a PNG or JPEG receipt under 5 MB.");
    }
    const worker = await window.Tesseract.createWorker("eng", 1, {
      workerPath: base + "worker.min.js",
      corePath: base + "tesseract-core-lstm.wasm.js",
      langPath: base.slice(0, -1),
      cacheMethod: "none",
    });
    try {
      const {data} = await worker.recognize(image);
      return data.text.slice(0, 12000);
    } finally {
      await worker.terminate();
    }
  };
})();
