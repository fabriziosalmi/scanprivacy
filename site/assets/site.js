// Progressive enhancement only: the site reads the same without this file.
// It remembers a language the visitor asks for by clicking it, and adds a "Copy" button to the
// code blocks that ask for one (pre[data-copy]).
(() => {
  // Nothing is stored until this click: a first visit leaves the browser as it found it.
  for (const link of document.querySelectorAll("a[data-lang-choice]")) {
    link.addEventListener("click", () => {
      try {
        localStorage.setItem("scanprivacy-lang", link.dataset.langChoice);
      } catch {
        // Storage is blocked: the link itself still says which language it wants.
      }
      // The two home pages share their section names, so the reader stays on the same section.
      if (location.hash && document.querySelector(".hero-text h1#top")) link.hash = location.hash;
    });
  }

  // The menu works without this file. With it, following a link to a section of the same page also
  // closes the menu, which would otherwise stay open over what was asked for.
  const menu = document.getElementById("site-menu");
  menu?.addEventListener("click", (event) => {
    if (event.target.closest("a") && menu.matches("[popover]:popover-open")) menu.hidePopover();
  });

  // A code block wider than its column scrolls: it must be reachable by keyboard to be scrolled.
  for (const pre of document.querySelectorAll("pre")) {
    if (pre.scrollWidth > pre.clientWidth) pre.tabIndex = 0;
  }

  // The rule catalogue. Without this every rule is on the page, and a link to one still lands on it.
  const rules = document.querySelector(".rules");
  if (rules) {
    const all = [...rules.children];
    const bar = document.createElement("div");
    bar.className = "rule-filter";
    bar.setAttribute("role", "search");
    const input = document.createElement("input");
    input.type = "search";
    input.placeholder = "Search by id, title, law or remedy";
    input.setAttribute("aria-label", "Search the rules");
    const count = document.createElement("p");
    count.className = "rule-count";
    count.setAttribute("role", "status");
    let severity = "";
    const text = new Map(all.map((rule) => [rule, rule.textContent.toLowerCase()]));
    const apply = () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      let shown = 0;
      for (const rule of all) {
        const fits = (!severity || rule.dataset.severity === severity) && words.every((w) => text.get(rule).includes(w));
        rule.hidden = !fits;
        shown += fits;
      }
      count.textContent = shown === all.length ? `${shown} rules` : `${shown} of ${all.length} rules`;
    };
    const buttons = ["", "critical", "high", "medium", "low", "info"].map((name) => {
      const button = document.createElement("button");
      button.type = "button";
      const total = all.filter((rule) => !name || rule.dataset.severity === name).length;
      button.textContent = `${name ? name[0].toUpperCase() + name.slice(1) : "All"} ${total}`;
      button.setAttribute("aria-pressed", String(!name));
      button.addEventListener("click", () => {
        severity = name;
        for (const other of buttons) other.setAttribute("aria-pressed", String(other === button));
        apply();
      });
      return button;
    });
    input.addEventListener("input", apply);
    bar.append(input, ...buttons, count);
    rules.before(bar);
    apply();
    const open = () => {
      const rule = location.hash && all.find((r) => r.id === location.hash.slice(1));
      if (!rule) return;
      input.value = "";
      buttons[0].click();
      rule.open = true;
      rule.scrollIntoView();
    };
    addEventListener("hashchange", open);
    open();
  }

  if (!navigator.clipboard) return;
  const italian = document.documentElement.lang === "it";
  const words = italian
    ? { copy: "Copia", label: "Copia il blocco di codice negli appunti", copied: "Copiato",
        done: "Copiato negli appunti", manual: "Premi Ctrl+C", failed: "Copia non riuscita" }
    : { copy: "Copy", label: "Copy the code block to the clipboard", copied: "Copied",
        done: "Copied to the clipboard", manual: "Press Ctrl+C", failed: "Copying failed" };

  for (const pre of document.querySelectorAll("pre[data-copy]")) {
    const wrap = document.createElement("div");
    wrap.className = "copyable";
    pre.replaceWith(wrap);
    wrap.append(pre);

    const button = document.createElement("button");
    button.type = "button";
    button.className = "copy";
    button.textContent = words.copy;
    button.setAttribute("aria-label", words.label);

    const status = document.createElement("span");
    status.setAttribute("role", "status");
    status.className = "sr-only";

    let timer;
    button.addEventListener("click", async () => {
      try {
        // In a block that shows a session, only the commands are worth pasting.
        const lines = pre.innerText.replace(/\n$/, "").split("\n");
        const commands = lines.filter((line) => line.startsWith("$ ")).map((line) => line.slice(2));
        await navigator.clipboard.writeText((commands.length ? commands : lines).join("\n"));
        button.textContent = words.copied;
        status.textContent = words.done;
      } catch {
        button.textContent = words.manual;
        status.textContent = words.failed;
      }
      clearTimeout(timer);
      timer = setTimeout(() => {
        button.textContent = words.copy;
        status.textContent = "";
      }, 2000);
    });
    wrap.append(button, status);
  }
})();
