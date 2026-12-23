# User manual in LaTeX: design

## Intent

A user manual (instruction manual) for ORGANizer replaces the long technical
README. It has its own look, is updated only when the owner asks (normally in a
dedicated session before a release), and the README becomes a short marketing
page that links to it.

## Goals

- One exported PDF, English, built from LaTeX sources in their own folder.
- Cover in Midnight `#111419`: logo (the app icon) and "ORGANizer" centred,
  "© Przemysław Kojs 2026" centred at the bottom, "Version X.Y.Z" top right.
- One neutral style throughout: nothing promised that the app lacks, nothing
  undersold.
- Building composite instruments from the voice library is emphasised in the
  manual and in the README.

## Non-goals

Other languages (later), an HTML version, developer documentation inside the
manual, bundling loopMIDI (only a link to its official page).

## Approaches

| Approach | Trade-off |
|---|---|
| **Own style on KOMA-Script + LuaLaTeX (chosen)** | Unique and fits the app; needs design work |
| Ready template (ElegantBook) | Fast, looks like many other documents |
| Fully dark manual | Matches the app, tiring to read and prints badly |

Theme: three prototypes (`docs/manual/prototypes/`, throwaway) are designed by a
subagent; the owner picks one and comments. **Open until then.** The prototypes
are deleted once the chosen one becomes the real style.

## Layout

```
docs/manual/
  style/        shared theme (class options, colours, cover)
  en/           main.tex, one file per chapter
  images/       screenshots and logo
  ORGANizer-Manual.pdf   the only exported file, committed
tools/build_docs.py          builds the PDF; version from organizer/__init__.py
tools/dev/docs_screenshots.py  takes the screenshots
docs/guides/documentation.md   how to update the manual
docs/guides/development.md     build, package and release notes from the README
```

Intermediate LaTeX files are git-ignored.

## Contents

1. What ORGANizer is (short, marketing tone; composites)
2. Installation (ZIP from GitHub; unsigned executable; loopMIDI and its two
   ports for use with an external host)
3. Quick start: from unpacking to the first sound
4. Connecting a host: Hauptwerk and GrandOrgue (both tested by the owner);
   other MIDI hosts should work
5. Overview of the window
6. One section per tab, in tab order, with annotated screenshots
7. Voice library and composite instruments (its own chapter)
8. MIDI reference for console builders (channels, notes, mirroring)
9. Your data: location, backup, update, removal
10. Hardware requirements and supported platforms
11. Troubleshooting
12. Limitations
13. Future plans
14. Glossary
15. What's new
16. Acknowledgements (Testers: Jan Kowalski, a placeholder; development tools)
17. Licences and trademarks (GPL v3, third-party libraries, Hauptwerk and
    GrandOrgue belong to their owners, sample-set licences are the user's duty)

The text is written from the code and the running app. The old README is partly
out of date (for example when the host's mirror is awaited) and is not a source
of truth on its own.

## Future plans list

Further refinement of the synthesizer sound; a visual instrument view; wider
testing across hardware, sample sets and Windows versions; code signing; wind
system modelling; reverberant space modelling; more faithful sample playback;
downloadable instrument presets; intelligent configuration assistance; general
polish and bug fixes based on feedback.

Code signing is also explained where installation is described: the application
is not yet code-signed, so Windows may report it as untrusted.

## AI assistance credit

Wording: "Designed and developed by Przemysław Kojs, with the assistance of
Claude Code, ChatGPT and Google Gemini." It appears in the manual's
Acknowledgements, at the end of the README and on the app's About tab (my
reading of "also in the code"). No per-file headers.

## README

Marketing description with composites, a screenshot or two, the link to the
English manual, the credit line, the licence. A note about other language
versions is added only when one exists.

## Updating

- `CLAUDE.md` gets the rule: the manual changes only when the owner asks.
- `docs/guides/documentation.md`: find changes since the last manual commit,
  update text, "What's new" and screenshots, rebuild, check the pages.
- `tools/release.ps1` rebuilds the PDF after it sets the version and includes it
  in the release commit, so the cover never shows the old number.

## Screenshots

The script runs the real app in the Midnight theme with a demo profile, a
temporary home folder (the user's own settings and library are never read or
shown) and no external MIDI needed, and saves one PNG per tab.

## Constraints

Only LaTeX packages and fonts already installed; no new runtime dependency of
the app.

## Left to the builder

Chapter file names, annotation technique for screenshots, contents of the demo
profile, exact wording.
