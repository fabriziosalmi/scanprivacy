# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versioning: [SemVer](https://semver.org/).

## [Unreleased]

## [0.1.11]

A review of every rule against its condition and its legal text. Claims a site could disprove are gone or say what was actually observed.

- **Behaviour change, refusal pass:** a consent platform that saves the refusal after a round trip is given the time to do so. The page was closed at once, and a site that honoured the refusal was reported as ignoring it (`PM-REJ-01`, critical). A cookie or key left from before the refusal is reported as still present, not as written again; `PM-REJ-02` is high instead of critical. `PM-REJ-01` needs a service that uses the device's storage.
- **Behaviour change, consent:** a banner the site wrote itself is recognised when it can be accepted; the report said there was none. A link to a notice hosted by iubenda, or an article naming a consent platform, is no longer taken for a consent mechanism. File servers that store nothing (jsDelivr, cdnjs, unpkg, Google Fonts and others) no longer count as services requiring consent, nor does a single image or what an embed loads inside itself.
- **Behaviour change, transfers and disclosure:** `PM-TRF-01` (high) no longer fires for a recipient the notice names and that relies on the EU-US Data Privacy Framework, nor for a country with an adequacy decision: those are `PM-TRF-02` (info). It no longer says that a company is "established in" the country of its group. `PM-DIS-01` is medium and probable instead of high and certain, because Art. 13(1)(e) also allows categories of recipients, and does not fire when a linked cookie policy could not be read.
- **Behaviour change, cookies:** `wordpress_test_cookie`, LinkedIn's `li_gc` and `lidc`, and the cookies that record a refusal are not tracking. Matomo's `_pk_*` is not determinable from outside. TikTok, Google Ads, Yandex, YouTube and Adobe identifiers are recognised. `__Secure-` and `__Host-` no longer make a cookie functional.
- **Behaviour change:** two customers of a shared platform (`a.github.io`, `b.github.io`) are two sites. A page of the site that leads to another one is not charged to it.
- New rule `PM-SEC-04` (high): the page is delivered over HTTP with no redirect to HTTPS (#72).
- Headers: HSTS with `max-age=0`, `frame-ancestors *`, `X-Frame-Options: ALLOW-FROM` and `no-referrer-when-downgrade` protect nothing and are reported; `origin-when-cross-origin` no longer is. Framing is judged on the page that holds the password field, not on the home page.
- Forms: a form whose visitor enters nothing, or only a search, is not a disclosure. Every form of the page is read, a repeated one once. `PM-IAM-03` names the page, not the destination. Session cookies are matched by whole name (`sidebar_state` was one) and only when they are the site's own.
- Vendors: Maps and reCAPTCHA on `www.google.com`, embedded Facebook and LinkedIn content, WordPress.com files, Vercel Web Analytics and the DoubleClick subdomains are named for what they are. Fastly is recognised.
- Notices: "Google Analytics is not used" is a denial. A link to a social profile, the word "clarity" or "plausible", "Adobe Reader" and text in an HTML comment declare nobody. A telephone number or a postal address is a contact. Recipients and transfers are conditional elements of Art. 13.
- `PM-AI-01`: the Italian preposition "ai" no longer counts as a disclosure, and a page about chatbots is not a chatbot.
- Relative links follow `<base href>`. Pages such as `/carta-dei-servizi` are no longer skipped. A robots.txt that answers with a server error forbids the scan, as RFC 9309 says. The certificate is checked against the public roots, so a company proxy's is not shown as the site's.
- Wording: the verdict says whether there are critical or high findings, not whether the site is "conformant". `PM-DPIA-01` says five criteria of nine cannot be observed (it said four). Singular forms and undetermined countries read correctly. ISO/IEC 27701 7.3.4 replaces 7.3.5; references that apply only to public bodies say so.

## [0.1.10]

What the engine could not see is no longer reported as something the site lacks.

- **Behaviour change:** a site that answers with an error page (a firewall's 403, a 500) is INCONCLUSIVE. The error page was assessed as if it were the site, and graded F for having no privacy notice. The report calls that outcome inconclusive in words too: it said "not conformant" beside it. In the refusal pass, a page that does not load after the refusal is INCONCLUSIVE too; it could be graded A.
- **Behaviour change:** a privacy notice the site links and the engine cannot read (a PDF or another file, a language the detectors do not cover, a robots.txt that forbids it, a 401, 403, 429 or 5xx, a timeout) is no longer reported as missing by `PM-DOC-01`, nor taken by other rules as saying nothing. The report states why it was not read. If nothing critical or high was found the grade is INCONCLUSIVE, since an unread notice cannot be called conformant. A notice that is not linked, or whose link answers 404, is reported as before.
- **Behaviour change:** `--fail-on` with a severity or `any-finding` exits 1 on an INCONCLUSIVE outcome. It exited 0 when a site had not been observed, so a gate on `critical` passed a site that was down. This includes the refusal pass when no refusal took place.
- A notice written into the page by a script, and one kept in a section of the home page (`#privacy`), are read.
- A denial no longer reaches past its own clause: "we do not sell data, we use Google Analytics" declares Google Analytics.
- Adobe Fonts is in the catalogue. For a service the catalogue does not know, a notice that writes one of its addresses names the recipient: `PM-DIS-01` required every address observed under that domain. An address the notice denies, or one of another customer of a shared platform, is still not declared.
- Art. 13: plain wordings of small sites are read as stating the controller, the rights, the purposes, the retention period and the right to complain ("il titolare è Mario Rossi", "i tuoi diritti", "artt. 15-22", "userò il tuo indirizzo solo per risponderti", "conservo i messaggi per 12 mesi"). No new false positive on the 17 corpus documents that could be fetched again.
- `PM-SEC-02` is low instead of medium, and no longer says that without a policy every request carries the full address of the page: current browsers send the domain only.
- API: addresses in 100.64.0.0/10 (carrier-grade NAT, overlay networks, the metadata service of one cloud) and 168.63.129.16 are refused like the other internal ones. A key with characters outside ASCII is answered 401 instead of 500.

## [0.1.9]

- **Behaviour change:** a third party the catalogue does not know, on a generic domain such as `.com`, is no longer reported as a transfer outside the EEA (`PM-TRF-01`, high, "established in unknown"). Its country is reported as not determined, by the new `PM-TRF-03` (medium), which asks for it to be established. Umami, whose country the catalogue does not hold, is treated the same way. Grades that rested only on that finding improve.
- GoatCounter is in the catalogue: operated from Ireland, hosted in Finland and Germany, nothing stored on the device. It was reported as two unidentified third parties, one of them outside the EEA.
- Site: the landing page exists in English and in Italian (`/it/`), written first for readers who are not technical, with a consulting section. Install, CI, method and limits are on their own pages (`/developers/`, `/it/sviluppatori/`). The report card gives each finding a plain sentence chosen by rule id (`site/plain.json`). A first visit to `/` from a browser whose first language is Italian goes to `/it/`; nothing is stored unless the visitor clicks the language link. The example report is observed once and published in both languages (`site/make_example.py`). The contact e-mail address comes from the `SITE_CONTACT_EMAIL` repository variable. The example report reads as findings, each with what to do first and its proof closed until asked for. The rule catalogue can be searched, and each rule opens to its meaning, its legal basis and what closes it.

## [0.1.8]

- The report states its own scope correctly. "Stated limits" and "Method" said a single page was observed also when several were; they now say how many. The command that repeats the scan carries the page budget and the language that were used, quotes the address, and no longer has a sentence of prose among the commands.
- The "pages observed" table, in the report and in the PDF, shows what was observed. A page whose address gained a trailing slash was printed with no status and 0 requests although the evidence held both. A page that was not visited now shows no count instead of 0, and when one is skipped for robots.txt the evidence of the pages after it carries their own kind and reason, not those of the page before.
- A request that was announced and never left the browser is no longer listed as a contact, as the browser's network stack reports it: one refused by the page's Content-Security-Policy or as mixed content (kept in the evidence under `refused_requests`), one queued for the whole visit on a slow page. A page whose policy blocked a third-party script was reported as contacting that company. Requests that left and got no answer are now listed: still in flight when the visit ends, or answered with a redirect the browser refused. On a page with more than 400 requests, a host first reached after the limit is no longer left out. A blocked or failed request is still listed where the browser cannot tell whether it left: in the HTTP API, in frames of another site, on pages with a worker or a popup, on pages that move the visitor to another, and for a host the page preconnects to. What a page sends when it is closed is not observed.

## [0.1.7]

- A host the privacy notice names by its address is declared: `PM-DIS-01` no longer fires for a service the catalogue does not know when the notice writes its address ("an instance run by the publisher at umami.example.net"). Only the privacy or cookie notice counts, every observed host has to be written (or its bare domain), and a sentence that denies the host does not count.
- Saying that no `_ga` cookie is set no longer counts as denying Google Analytics, so a notice that then states it uses the tool is not reported as contradicting the site.
- Art. 13: more ordinary wordings are read as stating recipients and purposes ("the site is hosted by ...", "used only to ...", "for the following purposes", "for one purpose only" and the Italian forms). Link disclaimers, denials and terms of use do not count. On the labelled corpus: precision 0.93 and recall 0.90 overall, 0.98 and 0.91 on the held-out documents; recall for purposes goes from 0.90 to 0.95.
- Reports are headed with what was observed. A scan of `chat.example.com` was titled "example.com", which reads as an assessment of the whole domain; the title now names the host, with the first path segment when it reads as a name. Credentials, parameters and deeper segments never go into the title.
- The areas a finding belongs to are named in the reader's language. The Italian report printed identifiers such as `supply-chain`.
- A report rebuilt from a stored result reads like the live one, SARIF included. The API after a restart, and anything reading a saved JSON, printed internal codes such as `non_eea` and `tracking`.
- CI runs the suite on Python 3.14 as well, and the package declares it: it is what Homebrew installs.

## [0.1.6]

- Reports read correctly again: 0.1.5 shipped headlines such as `Privacy assessment) {domain}` and many sentences punctuated with colons, left by a mechanical removal of long dashes. 151 lines repaired, punctuation only, and a test now rejects a catalogue sentence with an unclosed parenthesis or quote.
- Reports: addresses inside commands are printed as they are. Since 0.1.4 a command such as `curl -sSI {url}` came out with backslashes (`https:\\/\\/`) inside the code span. Elsewhere an address chosen by the site is now a code span, which is not clickable and reads cleanly in a terminal.
- A footer link whose text joins the notice with a second subject ("Privacy e trasparenza", "Privacy & Termini") is now followed. It was collected and then left unread, so a site with a notice behind such a link was reported as having none.

## [0.1.5]

- **Behaviour change:** verifying a keyless signature with `verify-attestation` now requires both `--identity` and `--oidc-issuer`. Left out, it used to accept any signer. Artefact names inside a statement must be plain file names beside it.
- Reports no longer use emoji or long dashes. The API builds PDFs off the event loop and sanitises the download file name.

- Observation: a service worker registration and the caches of the Cache API are storage on the visitor's device and are now listed, with their own verification steps. They were missed.
- AI component: `PM-AI-01` now requires something the page loads or builds (a script or frame from such a service, an element or custom element named as one). Words in an article, a code sample or a link are no longer taken for a chatbot.
- PDF: on macOS the libraries installed by Homebrew are found without setting any variable (a Python downloaded by `uv` does not search there). When they cannot be loaded, a run that asks for `--pdf` now stops before scanning, with an instruction and exit code 3, instead of failing after the scan with a traceback and exit code 1, the same code as a site that is not conformant.

## [0.1.4]

- Security: reports no longer let the scanned site write into them. Names a site chooses (cookie and storage key names, hosts, URLs, titles of documents, the domain of an unknown vendor) reach the Markdown report, the SARIF help text and the PDF through finding identifiers, parameters and evidence. A key such as ``_ga`  [text](https://example/)  ` `` closed a code span and put a clickable link in the Markdown report, and the PDF's "quick wins" sentence passed identifiers through as HTML. Such values are now escaped where they meet the report text (Markdown, SARIF help, fleet summary, diagram labels) and in the PDF, and links in the PDF are written only for `http` and `https` addresses. The JSON still holds what was observed, byte for byte. Checked with 42 payload and field combinations against the renderer GitHub uses: 38 of 84 renders let a payload act as structure before, none after. No file disclosure was possible: the PDF already refused any resource outside its templates.
- CI runs the suite on Python 3.13 as well, and the package declares it. A fleet PDF test looked for a placeholder in the compressed PDF bytes, where the same three bytes occur by chance in about 0.25% of runs; it now checks the HTML.

## [0.1.3]

- `scanprivacy scan --repeat N` (2 to 10) loads the page N times and reports how many loads showed each finding. The grade reported is that of the worst completed load; a load that did not finish is not counted as an absence; the other loads are kept in full and `scanprivacy verify` checks them. See "Repeating a scan" in the quickstart.

## [0.1.2]

- `scanprivacy install-browser` installs the Chromium build with the interpreter that runs scanprivacy, so an install with pipx or `uv tool` needs no second tool. The missing-browser message, the quickstart and the report's reproduction steps name it.
- The README and the quickstart start from `pipx install scanprivacy`; the PyPI page of 0.1.1 still shows the steps from a clone.

## [0.1.1]

First release published on PyPI.

- Reports: one design system for the PDF and the site, with bundled fonts. A page that never loaded is no longer summarised as one with no third parties and no cookies. How a document was found is shown in words in the English report, not as catalogue keys.
- Art. 13: the element detectors are measured on 21 labelled public notices (precision 0.93, recall 0.90; 0.98 and 0.89 on six held out while tuning), and six were widened to wordings the corpus showed they missed. Method and limits in `docs/art13-measurement.md`.
- Hosting platforms that cannot close a header finding: eleven measured, with sources, in `docs/platforms.md`.
- GitHub Action: run in CI against this project's own site, weekly and when it changes. The example workflow no longer says the action is unpublished.
- Site: content and referrer policy, preview image, sitemap, mobile layout, and a link to the shared privacy notice.
- Release: a version tag publishes to PyPI by trusted publisher, after checks on the tag and the built files.

## [0.1.0]

First public release. Passive observation engine with 27 passive rules and 4 refusal-pass rules, findings graph, verdict, EN/IT reports (Markdown, PDF), JSON evidence with verifiable digests, diff, SARIF, badge, signed attestation, HTTP API, GitHub Action. See "Known limits (v0.1)" in the README.
