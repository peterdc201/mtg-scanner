# Code signing policy

MTG Card Scanner's Windows program and its Setup are built by GitHub Actions from the public code
in this repository (see `.github/workflows/build.yml`). Nothing is built on anyone's own computer.

**Signing status:** the releases are not code-signed yet. The plan is free code signing for
open-source projects from [SignPath.io](https://about.signpath.io), with a certificate by the
SignPath Foundation. Once that's in place, this page will say so, and Windows will show
"SignPath Foundation" as the verified publisher.

## What gets signed

Only files built by GitHub Actions from this repository's code, in the release step of
`.github/workflows/build.yml`:

- `MTG-Card-Scanner.exe`: the program
- `MTG-Card-Scanner-Setup.exe`: the installer

Nothing else is signed: no other projects' programs, and nothing built on a personal computer.

## Who can do what

- **Committers and reviewers:** [peterdc201](https://github.com/peterdc201) (the repository owner).
  Changes from anyone else come in as pull requests and are reviewed before they're merged.
- **Approvers:** [peterdc201](https://github.com/peterdc201). Each signing request is approved by
  hand.

Everyone with these roles uses two-factor sign-in on GitHub (and on SignPath).

## Privacy

This program does not send information to other computers unless the person using it asks for it,
or as described here:

- **Scryfall** (api.scryfall.com, cards.scryfall.io): a card's name, set and number, to look up its
  picture, text and prices, and card pictures for the picture index if you download it. Your card
  photos are not sent.
- **Ollama** (on your own PC by default): the card photo, read by the local AI. If you point the
  app at an Ollama server on another computer, photos go there instead.
- **GitHub** (api.github.com): checking for and downloading updates.
- **Setting up the local AI**, when you ask for it: downloads Ollama and the AI model from their
  makers.
- **Currency rates** (ecb.europa.eu), only when you choose prices in a currency other than USD/EUR.
- **Your phone** on your own Wi-Fi, only when you use it as the camera.

Your collection and settings stay on your PC (in the `.mtg_scanner` folder in your user folder).
