# Updating the user manual

The manual changes only when the owner asks for it (for example
"Zaktualizuj dokumentację"), normally before a release.

Sources are in `docs/manual/`: `style/` (look and cover), `en/` (text, one file
per chapter), `images/`. The only exported file is
`docs/manual/ORGANizer-Manual.pdf`, which is committed.

1. Find what changed since the manual was last updated:

   ```powershell
   git log --oneline "$(git log -1 --format=%H -- docs/manual/en)..HEAD"
   ```

2. Retake the screenshots (temporary home folder, no devices are touched). Add a
   shot to `tools/dev/docs_screenshots.py` if there is something new to show.

   ```powershell
   python tools/dev/docs_screenshots.py
   ```

3. Update the chapters, checking every control name and behaviour against the
   code, not against older text. Check `\figmark` positions on changed figures.
   Add the new version to `en/chapters/23-whatsnew.tex` and review Limitations,
   Future plans, Requirements and Testers.

4. Build and look through every page. Before a release that changes the version,
   `tools/release.ps1` rebuilds the PDF with the new number by itself.

   ```powershell
   python tools/build_docs.py
   ```

Needs LuaLaTeX (MiKTeX) and the fonts Inter and Fira Mono installed in Windows.

Other languages get their own folder next to `en/`; the README mentions them
only once they exist.
