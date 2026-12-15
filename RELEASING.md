# Publishing DOMA on GitHub

DOMA checks the **latest GitHub release** of the repository named in `nd2fb/__init__.py`
(`GITHUB_REPO = "owner/name"`). Users get *Update available* at the bottom right and install
the new version with one click; nobody needs a GitHub account, and nothing costs money.

## Once

1. Create a free account at https://github.com and a repository, e.g. `DOMA`
   (public: anyone can download; private: only people you invite - the update check of the
   installed program only works for **public** repositories).
2. Set `GITHUB_REPO = "<your user name>/DOMA"` in `nd2fb/__init__.py`.
3. Upload the contents of this folder (not the zip): *Add file › Upload files*, or with
   GitHub Desktop (https://desktop.github.com). `.gitignore` keeps build files out.
4. Optional: connect the repository with https://zenodo.org (*GitHub* tab) - every release then
   gets a citable DOI.

## Every new version

1. Raise `APP_VERSION` in `nd2fb/__init__.py` (e.g. `3.20.1`) and upload the changed files.
2. On GitHub: *Releases › Draft a new release* › tag **`v3.20.1`** (v + exactly APP_VERSION),
   title e.g. `DOMA 3.20.1`, a few lines *What's new* (users see them in DOMA) › **Publish**.
3. The workflow `.github/workflows/release.yml` runs the self test, builds `DOMA_3.20.1.zip`
   and attaches it to the release (tab *Actions*, about 3 minutes). If the tag does not match
   APP_VERSION it stops with an error message.

Without the workflow you can build the zip yourself (`python tools/make_release.py`) and
attach it to the release by hand. If a release has no zip at all, DOMA downloads GitHub's
source archive instead - that works too.

## What users see

* At start (switch off: *Help › Look for Updates at Start*) DOMA asks GitHub for the latest
  release - only this request (IP address, DOMA version) leaves the computer.
* *Install Now* downloads the zip into `%LOCALAPPDATA%\DOMA\updates`, saves the project, closes
  DOMA and runs the installer, which starts the new version. *Skip This Version* hides the hint
  until the next version.
* Anyone who wants e-mails about new versions can use *Watch › Custom › Releases* on GitHub.

## Before the first public release

* Check with your employer (technology transfer / legal office) that you may publish DOMA
  under the GPL - software written as part of employment may belong to the employer
  (Sec. 69b German Copyright Act). If the university holds the rights, the copyright line in
  the About window and README has to name it.
* Licence: GPL-3.0-or-later (required because the bundled `readlif` is GPL-3.0; all other
  components are compatible). Keep `LICENSE`, `THIRD_PARTY_LICENSES.md` and `licenses/` in
  every release.
* DOMA is free of charge - do not charge for it (warranty rules become much stricter).
