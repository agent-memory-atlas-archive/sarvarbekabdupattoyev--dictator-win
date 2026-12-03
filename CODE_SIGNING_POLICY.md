# Code signing policy

> **Not in effect yet.** Dictator's installers are not code-signed today. This is the policy prepared for the
> [SignPath Foundation](https://signpath.org) open source program; it takes effect with the first release signed after
> the project is accepted ([docs/signing.md](docs/signing.md)). Until then Windows may show "Windows protected your PC"
> on a first install; compare the file with `SHA256SUMS.txt` on the release page.

Once in effect: free code signing provided by [SignPath.io](https://about.signpath.io), certificate by
[SignPath Foundation](https://signpath.org).

## What is signed

Only the Windows installer, `Dictator-Setup-<version>.exe`, published on this repository's
[GitHub Releases](https://github.com/sarvarbekabdupattoyev/dictator-win/releases) page.

- It is built from the tagged source of this repository by [`.github/workflows/release.yml`](.github/workflows/release.yml)
  on GitHub-hosted runners, and nowhere else. The workflow lints and tests the code, builds the installer with Inno
  Setup, installs it on a clean runner, updates that install in place, uninstalls it, and only then publishes it.
- The installer is uploaded as a GitHub Actions artifact and submitted to SignPath, which checks that it came from
  that workflow run before signing it (artifact configuration: [`.signpath/artifact-configuration.xml`](.signpath/artifact-configuration.xml)).
- Nothing else is signed with this certificate. The installer downloads its components at install time from their
  official sources and checks them itself: uv and Python by pinned SHA-256, the Python libraries by the hashes in
  `uv.lock`, the Microsoft Visual C++ runtime by Microsoft's signature. See [`installer/dictator.iss`](installer/dictator.iss).

Every release is also listed in `SHA256SUMS.txt` on the release page, and that file carries an Ed25519 signature
(`SHA256SUMS.txt.sig`) that Dictator's in-app updater checks before it installs an update
([`src/dictator/update/keys.py`](src/dictator/update/keys.py)).

## Team roles

| Role | Members |
|---|---|
| Committers and reviewers | [sarvarbekabdupattoyev](https://github.com/sarvarbekabdupattoyev) |
| Approvers | [sarvarbekabdupattoyev](https://github.com/sarvarbekabdupattoyev) |

- **Committers** may change the source without further review. Changes from anyone else (pull requests) are reviewed
  by a committer before they are merged.
- **Approvers** approve each signing request in SignPath by hand. No release is signed automatically.
- Everyone with one of these roles uses multi-factor authentication for GitHub and for SignPath.

## Privacy

See the [privacy policy](PRIVACY.md). In short: Dictator sends nothing to its developers. It talks only to the
services you set up in it (your AI model provider, Telegram if you connect it, and the like), and it checks this
repository's GitHub Releases for updates, which you can turn off.

## Checking a download

```powershell
Get-AuthenticodeSignature .\Dictator-Setup-*.exe | Format-List Status, SignerCertificate
Get-FileHash .\Dictator-Setup-*.exe -Algorithm SHA256        # compare with SHA256SUMS.txt
```

Report a problem with a signed file through [GitHub issues](https://github.com/sarvarbekabdupattoyev/dictator-win/issues).
