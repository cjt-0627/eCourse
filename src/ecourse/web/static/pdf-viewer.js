// The parent provides the already downloaded PDF, never an arbitrary URL.
addEventListener("message", async function receive(event) {
  if (event.origin !== location.origin || event.source !== parent || !(event.data?.pdf instanceof Blob)) return;
  removeEventListener("message", receive);
  const {pdf, name, language, dark} = event.data;
  try {
    const {default: EmbedPDF} = await import("./ui/embedpdf/embedpdf.js");
    EmbedPDF.init({
      type: "container", target: document.querySelector("main"),
      wasmUrl: new URL("./ui/embedpdf/pdfium.wasm", import.meta.url).href,
      fontFallback: null,
      fonts: {ui: null, signature: null},
      stamp: {manifests: []},
      documentManager: {initialDocuments: [{buffer: await pdf.arrayBuffer(), name}]},
      i18n: {defaultLocale: language},
      theme: {preference: dark ? "dark" : "light"}
    });
  } catch {
    parent.postMessage("embedpdf-error", location.origin);
  }
});
