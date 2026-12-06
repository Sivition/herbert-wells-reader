/* Start the reader with the current shared interface, or its installed fallback. */
(() => {
  "use strict";
  const setup = document.currentScript.dataset;
  const hub = "https://sivition.github.io/max-literary-reading-room/reader-runtime/";
  const app = new URL(setup.app, document.baseURI);
  const fallback = new URL(setup.fallback, document.baseURI);
  const allowedFile = /^reader-[a-f0-9]{64}\.js$/;
  const validIntegrity = /^sha384-[A-Za-z0-9+/]{64}$/;

  function script(url) {
    const element = document.createElement("script");
    element.src = url;
    element.referrerPolicy = "no-referrer";
    return element;
  }

  async function sharedRelease() {
    const abort = new AbortController();
    let remote;
    const timer = setTimeout(() => abort.abort(), 950);
    try {
      const response = await fetch(hub + "current.json", {
        signal: abort.signal, cache: "no-store", credentials: "omit", referrerPolicy: "no-referrer", redirect: "error"
      });
      if (!response.ok) return null;
      const release = await response.json();
      if (release.contract !== 1 || !allowedFile.test(release.asset) || !validIntegrity.test(release.integrity)) return null;

      return await new Promise(resolve => {
        remote = script(hub + release.asset);
        remote.crossOrigin = "anonymous";
        remote.integrity = release.integrity;
        window.acceptLiteraryReader = candidate => {
          if (candidate?.contract === 1 && candidate.ui?.statsText && candidate.ui?.create &&
              typeof candidate.commonStyle === "string" && typeof candidate.editionStyle === "string") {
            resolve({candidate, asset: release.asset});
          }
        };
        remote.onload = remote.onerror = () => resolve(null);
        abort.signal.addEventListener("abort", () => resolve(null), {once: true});
        if (abort.signal.aborted) resolve(null);
        else document.head.append(remote);
      });
    } catch {
      return null;
    } finally {
      clearTimeout(timer);
      remote?.remove();
      delete window.acceptLiteraryReader;
    }
  }

  function load(url) {
    return new Promise((resolve, reject) => {
      const local = script(url);
      local.onload = resolve;
      local.onerror = reject;
      document.head.append(local);
    });
  }

  async function start() {
    const release = await sharedRelease();
    if (release) {
      window.ReaderUI = release.candidate.ui;
      const style = document.createElement("style");
      style.textContent = release.candidate.commonStyle + (setup.layout === "editions" ? release.candidate.editionStyle : "");
      document.head.append(style);
      document.documentElement.dataset.readerRelease = release.asset;
    } else {
      await load(fallback.href);
      document.documentElement.dataset.readerRelease = "local";
    }
    await load(app.href);
  }

  start().catch(() => {
    document.documentElement.dataset.readerRelease = "unavailable";
    const message = document.createElement("p");
    message.textContent = "Читальня не загрузилась. Попробуйте открыть её ещё раз.";
    message.setAttribute("role", "status");
    document.body.prepend(message);
  });
})();
