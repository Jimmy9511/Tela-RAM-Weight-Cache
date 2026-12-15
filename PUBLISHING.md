# Publishing this package

Target repository: <https://github.com/Jimmy9511/Tela-RAM-Weight-Cache>

This package is the source tree intended for that repository. The release
asset is `Tela-RAM-Weight-Cache-v0.1.0.zip`, built from this tree. The
maintainer must authenticate to push; no credentials or tokens are stored in
this package.

## Suggested repository

- Name: `Tela-RAM-Weight-Cache`
- Visibility: public (the add-on source is intended to be inspectable)
- First tag: `v0.1.0`
- Release asset: `Tela-RAM-Weight-Cache-v0.1.0.zip`

`README.md` is the Chinese repository landing page (GitHub's default).
`README_CN.md` mirrors it, and `README_EN.md` is the English version with a
link back to the Chinese page. `RELEASE_NOTES.md` is Chinese-first with an
English section, written to be pasted as a self-contained GitHub Release body
(no relative file links). The release zip contains the complete package,
including `evidence/studio-ram-panel.png`.

## Commands (if you want to make a local git repo)

```powershell
cd Tela-RAM-Weight-Cache
git init
git add .
git commit -m "Tela RAM Weight Cache v0.1.0"
git branch -M main
git remote add origin https://github.com/Jimmy9511/Tela-RAM-Weight-Cache.git
git push -u origin main
```

The build environment had no global git identity; configure your own before
committing. Do not commit OSFMount binaries, tela binaries, model weights, or
user media.

## GitHub Release

1. Create tag `v0.1.0`.
2. Paste `RELEASE_NOTES.md` as the release body.
3. Attach `Tela-RAM-Weight-Cache-v0.1.0.zip` (and optionally the cropped
   `evidence/studio-ram-panel.png` if you want the release body itself to
   embed it; use the uploaded asset URL).
4. State clearly that OSFMount is not included and the release is a Studio
   add-on for v0.4.15.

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
