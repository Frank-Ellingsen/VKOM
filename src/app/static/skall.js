// Gir regelverksassistenten lagring og filnedlasting når den kjøres fra den lokale serveren.
(() => {
  const NOKKEL = "regelverksassistent";
  window.notebookAppApi = window.notebookAppApi || {
    async getAppState() {
      try { return JSON.parse(localStorage.getItem(NOKKEL)); } catch { return null; }
    },
    async setAppState(tilstand) {
      try { localStorage.setItem(NOKKEL, JSON.stringify(tilstand)); } catch { /* full eller sperret lagring */ }
    },
    triggerFileDownload({ content, contentType, filename }) {
      const url = URL.createObjectURL(new Blob([content], { type: `${contentType};charset=utf-8` }));
      const a = Object.assign(document.createElement("a"), { href: url, download: filename });
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    },
    notifyAppReady() {},
  };
})();
