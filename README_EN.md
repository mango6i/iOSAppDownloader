# iOS App Downloader

<p align="center">
  <a href="https://mango6i.github.io/iOSAppDownloader/?lang=en"><kbd>English</kbd></a>
  &nbsp;|&nbsp;
  <a href="https://mango6i.github.io/iOSAppDownloader/?lang=zh"><kbd>中文</kbd></a>
</p>

<p>
  <strong><font color="#d00000" size="5">This software is open-source and free. Beware of scams!!!</font></strong><br>
  <strong><font color="#d00000" size="4">This software never collects users' account passwords; the code is public and transparent!!!</font></strong>
</p>

A simple Windows tool for searching App Store apps, viewing older versions, and downloading selected versions as IPA files for installation with tools such as iMazing or 爱思助手.

## Features

- Apple ID email/phone-number sign-in with 2FA, using official ipatool v2.8.2
- Automatically tries the system proxy, local proxy ports, and direct connection
- The account session is valid only while the app is running; sign-out and exit clear it
- Version History provides “Official version list” and “Login-free lookup” modes
- Download queue supports up to 10 simultaneous tasks
- Each task shows its size, speed, progress, elapsed time, and remaining time
- Open the download folder directly after a task completes
- Language options: Follow system, Simplified Chinese, or English

## Usage

1. Double-click `iOSAppDownloader_v1.0.11.exe`.
2. Open Settings and sign in with an Apple ID. If two-factor authentication is enabled, enter the 6-digit code in the verification-code field.
3. Search for an app in App Search and double-click it to open Version History.
4. Choose “Official version list” or “Login-free lookup”, select versions, and add them to the download queue.
5. When a download finishes, click Open in the task row or use the Settings page to open the download folder.

**If sign-in fails, please configure a VPN yourself. This software does not provide one.**

When a region outside Mainland China is selected, the app warns that the Apple ID must have App Store access for that region. Login-free lookup may still show information, but official version retrieval and downloads may not work without a matching regional account.

## Screenshots

The following screenshots show the actual software interface. The account and path shown are public examples and do not contain user privacy.

### App Search

![App Search](images/01-search.png)

### Version History

![Version History](images/02-history.png)

### Download Queue

![Download Queue](images/03-downloads.png)

### Apple ID Settings

![Apple ID Settings](images/04-settings.png)

## Release

This repository contains the project source. Windows binaries are published only through GitHub Releases:

- `iOSAppDownloader_vVERSION.exe`: ready-to-use Windows build in Releases
- `ios_old_app_downloader.py`: main source file
- `ios_old_app_downloader.spec` and `appstore.ico`: packaging configuration and icon; the versioned filename and Windows metadata are generated from the application source
- `requirements.txt`: Python build dependencies
- `engine_adapter.py`: official CLI adapter, isolated sessions and cancellation
- `build_engine.py` / `ipatool/compat/`: reproducible upstream 2.8.2 build with a pinned app-private Apple root; no system certificate installation or disabled TLS verification
- `ipatool/majd/`: official ipatool v2.8.2 license/checksums; `prepare_engine.py` prepares the engine from its official release before source builds. Packaged EXEs already include it.
- `docs/releases/`: current-version release notes only; historical changes remain in `CHANGELOG.md` and Git history
- `docs/PROJECT_AUDIT.md`: current audit scope, fixes and verification limits

Download the latest EXE from Releases for normal use, or inspect the source and rebuild it in your own environment.

### Customizing the language and startup prompt

The Chinese and English UI strings are centralized in the `TRANSLATIONS` dictionary near the top of `ios_old_app_downloader.py`. Edit `startup_login_message()` to change the startup “Sign in first” dialog. Follow system uses the Windows/Qt locale, while a manual language choice takes effect immediately.

## API Source

The Windows backend is based on [majd/ipatool v2.8.2](https://github.com/majd/ipatool/releases/tag/v2.8.2), with an app-private pinned Apple root to avoid certificate-download HTTP 403, a shared known-storefront map, and non-secret region metadata for immediate account-region synchronization. It does not modify Windows certificate stores, disable TLS verification, use browser authentication, third-party signing servers, or the abandoned independent Python authentication implementation.

The app version is **v1.0.11**. This revision integrates modern authentication and local Anisette provisioning, live setup messages, phone-number Apple IDs, official version discovery/metadata and historical IPA downloads. Other-platform commands and the MCP server are not exposed.

Each launch has an isolated account directory and random keychain passphrase. Normal exit deletes account credentials and cookies while preserving non-secret runtime assets separately. Apple decides whether to require 2FA or push a trusted-device notification; the app cannot force either. Missing runtime components are downloaded and verified by upstream on first use, which may take longer.

Source setup: `pip install -r requirements.txt`, then `python prepare_engine.py` (reproduces the pinned source compatibility build, verifies the final executable, and reuses a verified engine). Build tools are temporary and not installed globally. Tests: `python -m unittest test_engine_adapter -v`. Build: `pyinstaller --clean --noconfirm ios_old_app_downloader.spec`. Offline packaged check: `iOSAppDownloader_v1.0.11.exe --self-test report.json`; it does not sign in or purchase anything. Use an isolated Python environment to avoid incompatible Qt extensions left by interpreter upgrades. End users need no Python, Go, or certificate installation.

Browsing and downloading do not automatically obtain an App Store license. Review any updated terms in Apple's official interface.
