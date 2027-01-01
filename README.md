# StrataBundle

A local AI agent for code, files, research and everyday tasks. It runs on your own PC with
[PolyStrata](https://github.com/simplexai-labs/PolyStrata) and Qwen4-35B-A3B.

It can edit files and run commands on your PC. It asks first by default; read [Permissions](#permissions) before you change that.

## Install

You need about 37 GB of free disk space, 24 GB of RAM or more for the recommended model size (16 GB for the smallest), and one of:

1. An NVIDIA RTX 20 series card or newer with 8 GB of memory and driver 580 or newer. Tested on Windows 11 with an RTX 5070 Laptop.
2. A recent AMD Radeon, Linux, or a Mac with Apple silicon. Supported by PolyStrata but not tested with StrataBundle yet.

Then:

1. [Download the zip](https://github.com/rivuh/StrataBundle/archive/refs/heads/main.zip) and extract all of it.
2. Windows: double-click `install.bat`. If Windows warns about an unknown publisher, that is because the file is not signed. Linux or Mac: run `sh install.sh`.
3. Answer the questions, or press Enter for the recommended answers. If it stops, run it again and it continues.

The installer adds Python if it is missing (Windows), PolyStrata v0.2.20-poly.18 with its ready-made engine, and the model from
Hugging Face. Every model file is checked against a pinned SHA-256. If PolyStrata with Qwen4 is already installed, it is reused.

Useful options: `--check` only checks the PC, `--home FOLDER` puts the model on another drive, `--model SIZE` picks a size,
`--polystrata FOLDER` uses an installed copy, and `--yes` accepts every recommended answer.

To uninstall, delete this folder, the shortcut, and the folder the installer named for the model
(`%LOCALAPPDATA%\StrataBundle` on Windows unless you chose another).

## Start

1. Use the StrataBundle shortcut, or `start.bat` (Windows) or `sh start.sh`. The model starts with it.
2. The page opens at http://127.0.0.1:8095.
3. Choose a project folder in Files, then describe a task. You can paste or drop pictures into the chat.

Close both windows to stop it. Closing the model's window frees the graphics card and RAM.

## Models

Open the Models tab, or press Change model at the bottom right.

1. **Use** switches to another installed model in about a minute. If it fails to start, the earlier one comes back.
2. **Add a model** lists the models PolyStrata supports and how well each fits this PC, then downloads and checks the one you pick.
3. **Use a file you have** adds a `.gguf` file from one of those model families. Other GGUF files cannot run.

Models that only read text cannot use pictures.

## Permissions

1. **Ask first** asks before edits, commands, web access and anything outside the project folder.
2. **Accept edits** saves edits inside the project folder without asking.
3. **Plan only** changes nothing.
4. **Full auto** asks only when a file tool leaves the project folder. Commands are not confined to that folder, so use it with care.

Rules look like `Run(git status*)`. Deny wins over ask, and ask wins over allow. A deny rule is a guard against mistakes, not a sandbox.
Commands you type in Terminal are yours and are not checked.

## Where things are kept

Sessions, settings, memory and the browser profile are in `data/`, which git ignores. Nothing is sent anywhere except web searches,
pages the agent opens, and any MCP server you add.

## Tests

`python -m unittest discover tests`

## License

StrataBundle is under the [MIT License](LICENSE). PolyStrata and each model have their own licenses.
`app/static/fonts` holds Sixtyfour and Spline Sans Mono, both under the SIL Open Font License (the texts are beside them).
