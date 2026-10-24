# Sub Rosa

**English** · [Türkçe](README.tr.md)

A local tool that reversibly masks sensitive data before you send text to AI tools.

Sensitive values are replaced with meaningless tokens, the text is sent to the AI tool in
that form, and when the response is pasted back the tokens are turned into their original
values again. This keeps your data on your machine while the AI's answer stays usable.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/flow-en-dark.svg">
  <img alt="Masking and restoring flow" src="docs/flow-en-light.svg" width="820">
</picture>

The same value always maps to the same token, so relationships between repeated values are
preserved and the AI does not lose track of what refers to what.

No network access is required, nothing is sent anywhere, and no language model is used for
detection.

---

## Installation

The only requirement is Python 3.9 or newer. No administrator rights are needed;
dependencies are installed into a virtual environment inside the project folder and the
system is left untouched. Works on Windows, macOS and Linux.

The setup script creates the virtual environment, downloads the dependencies and the
language model, then runs a mask–restore round trip to verify the installation.

### Windows

If Python is not installed, get it from [python.org](https://www.python.org/downloads/) and
tick **Add python.exe to PATH** during installation.

After downloading the repository, double-click these files in order:

| File | Purpose |
|---|---|
| `setup.bat` | Installs everything; run once |
| `run.bat` | Starts the application and opens the interface |
| `install-shortcut.bat` | Adds a desktop shortcut |

### macOS and Linux

```bash
git clone https://github.com/loveforbeatrice/subrosa.git
cd subrosa
./setup.sh
./run.sh
```

Run `./install-shortcut.sh` for a desktop shortcut; it creates a `.command` file on macOS
and a `.desktop` file on Linux.

### After starting

The server listens on `127.0.0.1:8600` and the interface opens in your browser. If the port
is taken, change it with `SUBROSA_PORT`:

```bash
SUBROSA_PORT=8700 ./run.sh          # macOS, Linux
```

```bat
set SUBROSA_PORT=8700 && run.bat     :: Windows
```

---

## Interface

The interface is available in English and Turkish; the language is picked from your browser
and can be changed from the switcher at the bottom of the sidebar.

| Tab | Purpose |
|---|---|
| **Mask** | Text is entered and detected fields are replaced with tokens. |
| **Restore** | Tokenised text is entered and the original values are brought back. |
| **Compare** | Two sources (masked or raw) are compared record by record and field by field. |
| **Vault** | Token to original value mappings; search, filter and export. |
| **Rules** | Masking types are built interactively, edited, exported and imported. |

Both tabs work without a button: paste text and the result appears.

Restoring runs as soon as the text changes — it only reads the vault. Masking waits until
typing stops, because it generates tokens and writes them to the vault permanently: running
on every keystroke would store the half-typed values too, leaving entries like `10.10.10.1`
and `10.10.10.10` behind while you type `10.10.10.100`. Pasted text arrives complete, so it
is masked immediately.

Detected fields are highlighted while you type. That preview only analyses the text — no
tokens are generated and nothing is written to the vault until masking actually runs.

### Correcting the detections

Detection is not always right, so it can be corrected before masking. Every detected value
appears as a chip below the input:

- **Click a chip** to leave that value unmasked; it stays struck through and is skipped.
- **Select text and press "Mask selection"** to mask something that was not detected.
  Click its chip again to undo.

Corrections apply to the value, not to one position: excluding an address skips every
occurrence of it in the text. Because preview and masking use the same detection pass, what
you see highlighted is exactly what gets masked.

Shortcuts: `Ctrl`+`Enter` runs immediately without waiting, `Ctrl`+`K` opens vault search.
On macOS use `⌘` instead of `Ctrl`.

---

## Command line

The same engine and the same vault are available from a terminal, so a value masked in the
interface has the same token on the command line.

```bash
cat app.log | ./subrosa mask > masked.log     # mask a file
./subrosa unmask < response.txt               # restore an AI response
./subrosa mask --stats < app.log              # print a summary to stderr
./subrosa mask --json < app.log               # masked text plus statistics as JSON
./subrosa mask --relations < export.txt       # append similarity hints (tokens only)
./subrosa mask --workers 4 < huge.log         # number of analysis processes
```

Large files are masked in blocks as they are read, so memory use stays flat; the output is
the same as masking the file in one go.

The manual corrections available in the interface work here too:

```bash
./subrosa mask --exclude 10.0.0.1 --include ORDER-4821 < app.log
```

Vault and rules can be managed the same way:

```bash
./subrosa vault list --format csv
./subrosa vault clear --yes
./subrosa rules list
./subrosa rules infer AC-12345 AC-67890      # print the derived pattern
./subrosa rules import team-rules.json
```

On Windows, or without the wrapper script, use `venv/bin/python -m masking …`
(`venv\Scripts\python -m masking …` on Windows).

---

## Detection coverage

The following format-based, language-independent types are scanned by default:

`IP_ADDRESS` · `EMAIL_ADDRESS` · `CREDIT_CARD` · `IBAN_CODE` · `PHONE_NUMBER` · `URL` · `CRYPTO`

Detection is not based on pattern matching alone — values are also validated:

- **Card numbers** must pass the Luhn checksum. `4111 1111 1111 1111` is detected,
  `1234 5678 9012 3456` is not.
- **Phone numbers** are validated against the country's numbering plan using
  [phonenumbers](https://github.com/daviddrysdale/python-phonenumbers). The default regions
  are `TR`, `US`, `GB` and `DE`, configurable via `PHONE_REGIONS` in `masking/engine.py`.

Detection of person, organisation and location names is optional and enabled from the
interface. It relies on a statistical model, so it is less certain than the format-based
types; the model is trained on English text and produces a high false-positive rate on
other languages.

---

## Custom rules

If a format is not covered by the built-in types — an API key, an access token, a customer
number, an internal host name — enter a few example values on the Rules tab. The tool works
out the common structure and derives a generalised rule.

For example, in addresses like `10.20.30.40:8080` the IP part is detected by default but the
port is left exposed. Given these examples:

```
10.20.30.40:8080
192.168.1.55:9090
172.16.4.2:5432
```

the derived rule is:

```regex
\b\d+\.\d+\.\d+\.\d+:\d+\b
```

The more varied the examples, the more broadly the rule generalises. If every example has
the same length and structure the tool treats that as fixed; when examples vary in length or
word count, those parts are left flexible.

### Masking only part of a match

A rule normally masks everything its pattern matches. If the pattern needs surrounding
context to identify a value but that context should stay visible, name the part to mask
`value`:

```regex
\|[ \t]*(?P<value>[^|\s][^|\n]*?)[ \t]*(?=\||$)
```

This matches each pipe-delimited field including its separators, but only the field text
is masked — the pipes and spacing stay in place, so `a 4821|Acme AS|ME_150M_P` becomes
`a msk-id-…|msk-desc-…|msk-desc-…`. Two rules of this kind ship by default for records in
that shape (`RECORD_ID` for the number before the first pipe, `DESCRIPTION` for each field
after it); remove them from `config/patterns.json` if your data does not use pipes.

### Structured records: fields with a meaning

Some values are records rather than single values — a circuit inventory line, for
example:

```
ABCDE LTD ŞTİ | 50M | METRO_ETHERNET
```

Masking the whole line as one token hides everything, including what you still need for
the analysis (is it the same capacity? the same service type?). A *record rule* splits
the match into fields; each field gets a **meaning** (a type) and an **action**:

| Field | Meaning | Action | Result |
|---|---|---|---|
| `musteri` | Customer | mask | `msk-cust-4821930-1` |
| `kapasite` | Bandwidth | keep | `50M` |
| `tur` | Service type | keep | `METRO_ETHERNET` |

Build one on the Rules tab with **New rule**, step by step and without writing a regex: paste
example lines, a shape (simple value / record / regex) is suggested automatically; for a record
the fields are split for you (select any part of the example with the mouse and press **Make
field** to add your own), you give each field a meaning and an action, and the pattern is
composed. You can also start from a regex with named groups — **Generate example** produces a
matching sample — and test the rule live against as many lines as you like before saving.
Rules can be edited later.

Because a field's token depends only on its meaning and value, the same customer gets the
same token in every rule and every source that maps it to *Customer*: masked data coming
from an inventory export and from an alarm log stays comparable.

Fields marked *keep* stay visible and are protected from other custom rules (such as the
pipe-segment rule). Built-in detectors (e-mail, IP, card, …) still run inside them, so a
loose pattern cannot leak personal data. Parts of a match that are not fields are scanned
normally. A record matches within one line unless the rule is allowed to cross line
boundaries, so the result does not depend on how a large file is split into blocks.

### Meanings: equivalence and families

A meaning decides how values compare. Two settings:

- **Equivalence** — different spellings of the same thing: `50M`, `50 Mbps`, `0.05G`; `ABCDE
  Ltd. Şti.` and `abcde ltd sti`.
- **Family** — different values with the same root. Values of a grouped meaning share a
  token stem and differ only in the member number:

  ```
  ABCDE LTD ŞTİ   → msk-cust-4821930-1
  ABCDE Telekom   → msk-cust-4821930-2      root "abcde"
  Mavi Holding    → msk-cust-7710042-1
  ```

  Anyone reading the masked text — you or an AI — can tell the first two belong together
  without seeing either name. Company roots drop legal forms (Ltd, Şti, A.Ş., GmbH …) and
  generic sector words (Telekom, Bilişim, Holding …) and ignore Turkish casing.

Built-in meanings: Customer (grouped by root), Bandwidth (grouped by canonical capacity),
Service type, Circuit ID, Site, Text, Number. Detection types can be grouped too — IP
addresses by /24 network, e-mail addresses by domain — from the meanings panel. New
meanings live in `config/types.json`. Tokens already in the vault never change; a new
setting applies to values masked afterwards.

### Similarity hints

With **Similarity note** on (or `--relations` on the command line), masking appends a
short block that lists related tokens — never the values — for name-like meanings:

```
# subrosa · benzerlikler (yalnızca token, orijinal değer yok)
msk-cust-4821930-1 ~ msk-cust-5530118-1  similar 0.86
```

This covers what the token stem cannot: spellings that are close but fall into different
families (`ABCDE` / `ABCDEE`). Codes such as circuit numbers are excluded; spelling
similarity says nothing about identifiers.

### Comparing two sources

The **Compare** tab takes two texts (masked, raw or mixed), restores tokens locally,
extracts records with the record rules and pairs them across the sources. Every field gets
a relation: identical, equivalent (`50M` = `50 Mbps`), same root, similar (with a score)
or different (with the difference for numbers, `50M → 100M (×2)`). Values found outside
records are related the same way. Comparison never writes to the vault.

### Moving rules between machines

Rules live in `config/patterns.json` and can be exported as JSON from the interface. The
export also carries your meanings (`config/types.json`), so a *Customer* field groups the
same way on the receiving side; older exports (a plain list of rules) still import.
Importing works in two modes: *merge* keeps existing rules and updates ones with the same
name, while *overwrite* replaces all of them. Every rule is validated before anything is
written.

The file contains only pattern definitions and carries no masked data.

---

## Performance

Masking scales to large logs and exports:

- Lines are analysed independently, so repeated lines are analysed once and large inputs
  are spread over worker processes (`SUBROSA_WORKERS`, default: CPU count − 1, at most 6;
  `1` disables it). Workers start on demand and stop after two idle minutes.
- The phone recognizer skips digit groups too short to be a valid number in any numbering
  plan before parsing them; the bound comes from the numbering-plan metadata, so results
  are identical.
- Tokens for a whole document are read and created in one vault transaction.
- On the command line, input without line-spanning rules is masked in blocks, so memory
  use does not grow with file size.
- The interface pages the vault on the server and does not reload it after each run.

On an Apple M1 Pro, a 50,000-line mixed log (IPs, e-mail, phones, cards, IBANs) masks at
about 7,800 lines/s, against about 2,000 before; comparing 20,000 records with 20,000 takes
under 3 s.

---

## Architecture

```
server.py              HTTP API and interface hosting (FastAPI)
masking/
  engine.py            analysis, record fields, masking, restoring, comparison
  recognizers.py       rule loading, validation and pattern derivation from examples
  semantics.py         meanings: token labels, equivalence and family normalisers
  builder.py           rule builder: example generation, field splitting, regex composing
  similarity.py        value and record similarity
  store.py             token–value vault (SQLite)
web/                   interface; HTML, CSS and JavaScript with no external dependencies
config/patterns.json   custom rule definitions
config/types.json      custom meanings (optional)
```

The detection layer is built on [Microsoft Presidio](https://github.com/microsoft/presidio).
Presidio itself is unmodified; token generation, the vault, rule derivation and the
interface are layered on top.

### HTTP API

The endpoints used by the interface can also be called directly.

| Endpoint | Purpose |
|---|---|
| `POST /api/preview` | Analyses text without generating tokens or writing to the vault |
| `POST /api/mask` | Masks text and records the mappings (`relations: true` adds similarity hints) |
| `POST /api/unmask` | Turns tokens back into their original values |
| `POST /api/compare` | Compares two texts record by record and field by field |
| `GET /api/lookup` | Searches, filters and pages the vault (`q`, `type`, `family`, `limit`, `offset`) |
| `GET /api/stats` | Vault and rule counts |
| `GET /api/lookup/export` | Exports the vault as CSV or JSON |
| `DELETE /api/lookup` | Clears the vault |
| `GET /api/rules` | Lists the defined rules |
| `POST /api/rules/infer` | Derives a rule from the given examples |
| `POST /api/rules/segment` · `compose` · `sample` · `test` | Rule builder; never write anything |
| `POST /api/rules` | Adds or updates a rule |
| `GET /api/types` · `POST /api/types` · `DELETE /api/types/{type}` | Meanings |
| `GET /api/rules/export` · `POST /api/rules/import` | Moves rules between machines |

---

## Limitations

- Person and organisation name detection is only reliable in English text.
- Regular expressions in imported rule files are not checked for safety; a pathological
  pattern can make masking slow.
- Company roots are rule-based: two companies whose distinctive word is the same generic
  word ("Türk Telekom", "Türk Bilişim" → "turk") share a family. Similarity scores still
  tell them apart.

---

## Development

```bash
venv/bin/python -m pip install -r requirements-dev.txt
venv/bin/python -m pytest
```

The tests run against a temporary vault, so your own data is untouched.

## Contributing

Issues and pull requests are welcome. Rule definitions for new data types and format
validation for additional countries are particularly useful contributions.

---

## License

MIT. See [LICENSE](LICENSE) for details.
