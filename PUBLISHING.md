# Publishing this package

Target repository: <https://github.com/Jimmy9511/Tela-RAM-Weight-Cache>

This package is the source tree intended for that repository. The release
asset is `Tela-RAM-Weight-Cache-v0.2.1.zip`, built from this tree. The
maintainer must authenticate to push; no credentials or tokens are stored in
this package.

## Current release

- Tag: `v0.2.1`
- Tested target: Tela-H3-Studio **v0.5.1**, tela v0.5.21, OSFMount 3.3.1000
- Release asset: `Tela-RAM-Weight-Cache-v0.2.1.zip`
- Previous releases: `v0.2.0` (same-family envelope reuse; superseded by the
  one-pass/two-pass stage fix) and `v0.1.0` (Studio v0.4.15, kept in git history)

`README.md` is the Chinese repository landing page (GitHub's default).
`README_EN.md` is the English version with a link back to the Chinese page.
`RELEASE_NOTES.md` is Chinese-first with an English section, written to be
pasted as a self-contained GitHub Release body (no relative file links). The
release zip should contain the complete package, including
`evidence/studio-ram-panel.png` (from v0.1.0; v0.2.x UI additions are documented
in the README) and the updated `tests/`.

## Commands

The working copy already has `origin` configured. To make the release commit:

```powershell
cd Tela-RAM-Weight-Cache
git add -A
git commit -m "Release v0.2.1: one-pass/two-pass stage reuse, no stage-switch recalibration"
git tag -a v0.2.1 -m "Tela RAM Weight Cache v0.2.1"
git push origin main
git push origin v0.2.1
```

Do not commit OSFMount binaries, tela binaries, model weights, or user media.

## GitHub Release

1. Create tag `v0.2.1` (or push the local tag).
2. Paste `RELEASE_NOTES.md` as the release body.
3. Attach `Tela-RAM-Weight-Cache-v0.2.1.zip` (and optionally the cropped
   `evidence/studio-ram-panel.png` / a `.sha256` file).
4. State clearly that OSFMount is not included, Studio v0.5.1 is the tested
   target, and v0.4.15 is not re-tested in this round.

## Before publishing: compliance checklist

- [ ] Do not add OSFMount files unless PassMark has granted written
      redistribution permission for the exact version/files.
- [ ] Keep `LICENSE` (Source-Available Community License v1.0) and the
      upstream copyright notice. Mark the add-on's modifications; the patch
      markers and this package's installer do that.
- [ ] Do not add tela binaries/source or model weights.
- [ ] Review `COMPLIANCE.md` and the current upstream terms yourself.
- [ ] Accept that no GitHub CI has run; the evidence is from the local
      Windows machine described in the README files.
