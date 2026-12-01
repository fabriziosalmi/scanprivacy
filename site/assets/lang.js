// Loaded only by the English home page, before it is painted. It sends the visitor to the Italian
// page when they chose Italian here before, or, with no choice on record, when the first language
// of their browser is Italian. It reads storage and never writes it: only a click on the language
// link does (site.js). "?lang=" in the address is a request for this language and ends the matter,
// so no link and no choice can loop. Deep links to other pages are never redirected.
(() => {
  if (location.pathname !== "/" && location.pathname !== "/index.html") return;
  if (new URLSearchParams(location.search).has("lang")) return;

  let chosen = null;
  try {
    chosen = localStorage.getItem("scanprivacy-lang");
  } catch {
    // Storage is blocked: the browser's language is all there is.
  }
  const preferred = (navigator.languages && navigator.languages[0]) || navigator.language || "";
  const wanted = chosen || (/^it(-|$)/i.test(preferred) ? "it" : "en");

  // Run before the page loads and with replace(): no history entry is left to bounce back from.
  if (wanted === "it") location.replace("/it/" + location.search + location.hash);
})();
