<!-- SPDX-FileCopyrightText: 2026 Digital Archon -->
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Security policy

## Reporting a vulnerability

Don't open a public issue or pull request for a vulnerability. Report it
privately with GitHub's private vulnerability reporting: **Report a
vulnerability** on the repository's
[Security tab](https://github.com/DigitalArchon/DAHungarianTutor/security). Give the
details and, if you can, the steps to reproduce it. The report is seen only by
the maintainer and you.

What to expect from a one-person project with no bug bounty:

- an acknowledgement within **7 days**, and an assessment (is it a
  vulnerability, how serious) within **14**;
- a fix released within **90 days** of the report, sooner for anything that
  leaks a key or what you expect to stay on your computer; if a fix will take
  longer, you're told why and when;
- the vulnerability is published, with a GitHub security advisory and a note in
  the release, once the fix is out or at 90 days, whichever comes first, unless
  we agree otherwise; you're credited unless you'd rather not be named.

## Supported versions

DAHungarianTutor is in public beta. Only the latest release (or `main`) gets
fixes.

## What's in scope

Anything that breaks one of DAHungarianTutor's promises, for example:

- an API key leaving the keyring other than in the request to its own provider:
  into a file, a log, a URL or another provider's request;
- anything reaching the network that
  [Security and privacy](docs/security-and-privacy.md) doesn't list, plain
  http to an address beyond your own network, a redirect followed away from
  https, or certificate checks turned off;
- telemetry: the app sending anything about itself, its use, your computer or
  its errors, a request naming your system, processor or Python, or a way
  around what [No telemetry](docs/security-and-privacy.md#no-telemetry)
  describes (a switch it misses, known telemetry code it doesn't refuse);
- a deck, collection, course or add-on folder (or a reply from a model or from
  AnkiConnect) making the app write outside its profile, run code, or read files
  it wasn't given;
- another program or another account reaching the app through its D-Bus service
  or its single-instance socket for more than "show a lesson" and "show the
  words";
- the app freezing for good on something it waits for (a model, the keyring, the
  desktop, a download);
- an AppImage that isn't what its commit builds: `verify-reproducible.sh` giving
  another checksum than the one published.

Weaknesses in what DAHungarianTutor uses (Qt, Python and its packages, Hunspell, Piper,
the AI providers) belong to those projects, though a heads-up is welcome if
DAHungarianTutor can work around them.

## Bugs that aren't vulnerabilities

Anything else, a wrong answer or a card, an import that goes wrong: open an
issue at <https://github.com/DigitalArchon/DAHungarianTutor/issues>. An issue is public:
leave your keys and anything private out of it.

How DAHungarianTutor handles your data, keys and network requests, and the limits of
what it can protect, is described in
[docs/security-and-privacy.md](docs/security-and-privacy.md).
