# Contributing

Signifer is a small project, built with Claude Opus 5.6. You can use AI agents too. Whatever you use, understand your
change and check that it works.

## The best way to help

- **Try it on another laptop.** Only the Legion 5 16IRX9 (83DG) has been tested.
  [Tell us](https://github.com/spicyneutrino/signifer/issues/new?template=laptop.yml) what works and what does not. The form
  asks for a report that the app writes for you, without your user name or serial numbers.
- **Report a bug.** Search the [open issues](https://github.com/spicyneutrino/signifer/issues) first, and add to the
  one that matches.
- **Report a security problem in private**, with
  [this form](https://github.com/spicyneutrino/signifer/security/advisories/new), not in an issue.

## Pull requests

- **Bug fixes** are welcome. For a larger one, open an issue first.
- **New features** need an issue first, so you do not spend time on something that does not fit.
- **One problem per pull request.** Leave out cleanup that the fix does not need.
- **Show that it works.** Say what you ran, on which laptop, and what you saw. Say what you could not check. For a
  change to the window, add pictures from before and after.
- **Name the agent.** If you used one, end with its name, for example "Claude Opus 5.6".

A pull request that follows all this can still be closed.

## Before you open one

The [development notes](docs/development.md) explain how to run the tests and how to try the app with simulated hardware.
Coding agents also have to follow [AGENTS.md](AGENTS.md). Some rules are there to keep people and laptops safe:

- Lighting must never flash more than three times a second. The tests check each animation and game, and the player
  holds back anything that would add a fourth flash.
- Never add a power limit or a keyboard message that you have not tried on that model.
- The app connects to the internet only to [update itself](docs/guide.md#updates), and only after the user chooses that. It
  sends nothing about the user or the laptop, and stores only what it needs.

Your contribution is under the project's license, [GPL-3.0-only](LICENSE).
