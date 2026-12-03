# Signing the installer with SignPath Foundation

Windows shows "Windows protected your PC" (SmartScreen) for an unsigned installer. Dictator's installer is signed for
free by the [SignPath Foundation](https://signpath.org) open source program; the release workflow does the signing,
and this page lists the one-time setup. The public policy is [CODE_SIGNING_POLICY.md](../CODE_SIGNING_POLICY.md).

## 1. Before applying

- GitHub: two-factor authentication on for every maintainer (Settings → Password and authentication). SignPath
  requires it for GitHub and for SignPath itself.
- The repository is public, under Apache-2.0, built by GitHub Actions on GitHub-hosted runners, and already released
  (v0.3.0) — all required by the program.
- The policy ([CODE_SIGNING_POLICY.md](../CODE_SIGNING_POLICY.md)) has the team roles and links the privacy policy
  ([PRIVACY.md](../PRIVACY.md)); Setup shows the privacy summary (`installer/privacy-*.txt`) after the license.
- The program wants the home page, the download page and the release page to name the "Code signing policy" and
  SignPath. Those lines were taken out (2026-12-03) so that nothing claims signing before the project is accepted.
  Put them back right before applying, and update `tests/test_signing_policy.py`
  (`test_nothing_claims_signing_before_approval` becomes the opposite check):

  - `README.md`, under **Feedback** (the uz/ru READMEs the same, with their own "Privacy" word):

    ```markdown
    **Code signing policy:** [CODE_SIGNING_POLICY.md](CODE_SIGNING_POLICY.md) — Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org). Privacy: [PRIVACY.md](PRIVACY.md).
    ```

  - `site/index.html`, after the footer's `foot.p` paragraph, and a "Code signing policy" link among the footer links:

    ```html
    <p class="sign">Free code signing provided by <a href="https://about.signpath.io" target="_blank" rel="noopener">SignPath.io</a>, certificate by <a href="https://signpath.org" target="_blank" rel="noopener">SignPath Foundation</a> · <a href="https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/CODE_SIGNING_POLICY.md" target="_blank" rel="noopener">Code signing policy</a></p>
    ```

  - `installer/RELEASE_NOTES.md`, above the Privacy line:

    ```markdown
    Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).
    **Code signing policy:** [CODE_SIGNING_POLICY.md](https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/CODE_SIGNING_POLICY.md)
    ```

  - `CODE_SIGNING_POLICY.md`: replace the "Not in effect yet" note with the plain attribution line once the first
    signed release is out.

## 2. Apply

Open <https://signpath.org/apply> and fill in the form, for example:

| Field | Value |
|---|---|
| Project | Dictator for Windows |
| Repository | https://github.com/sarvarbekabdupattoyev/dictator-win |
| Homepage / download page | https://diktator.uz |
| License | Apache-2.0 |
| Code signing policy | https://github.com/sarvarbekabdupattoyev/dictator-win/blob/main/CODE_SIGNING_POLICY.md |
| Build system | GitHub Actions (`.github/workflows/release.yml`), GitHub-hosted runners |
| What is signed | `Dictator-Setup-<version>.exe` (Inno Setup installer) |
| Description | An AI agent for Windows and Telegram with voice dictation; port of Telegram's Dictator for macOS |

The Foundation reviews the project (they ask for a verifiable reputation, so expect questions). Wait for their reply.

## 3. After approval, in SignPath

1. Turn on two-factor authentication for your SignPath account.
2. Open the project they created (note its **slug**, e.g. `dictator-win`) and the **organization ID** (Organization
   settings).
3. Trusted build systems: link **GitHub.com** to the project.
4. Artifact configurations: create one from [`.signpath/artifact-configuration.xml`](../.signpath/artifact-configuration.xml)
   and make it the default. It signs the one `Dictator-Setup-*.exe` inside the uploaded artifact. The program asks for
   metadata to be "set and enforced": Setup's file properties carry ProductName `Dictator` and the version, but Inno
   Setup pads these strings with spaces (every Inno-built `.exe` does), so ask SignPath whether a
   `product-name="Dictator"` restriction matches a padded value before adding it — otherwise signing would fail.
5. Signing policies: use `release-signing` (note its slug if it differs). You are its approver.
6. Users: create a CI user (or an API token for your user) with the **Submitter** role on `release-signing`, and copy
   its API token.

## 4. In GitHub

Run these yourself (the token is a secret: `gh` asks for it, it never goes into a file or a chat):

```powershell
gh secret set SIGNPATH_API_TOKEN -R sarvarbekabdupattoyev/dictator-win
gh variable set SIGNPATH_ORGANIZATION_ID -R sarvarbekabdupattoyev/dictator-win --body "<organization id>"
```

Only if your slugs differ from the defaults (`dictator-win`, `release-signing`):

```powershell
gh variable set SIGNPATH_PROJECT_SLUG -R sarvarbekabdupattoyev/dictator-win --body "<project slug>"
gh variable set SIGNPATH_SIGNING_POLICY_SLUG -R sarvarbekabdupattoyev/dictator-win --body "<policy slug>"
```

## 5. Releasing

Push a tag as usual (`git tag vX.Y.Z && git push origin vX.Y.Z`). With `SIGNPATH_ORGANIZATION_ID` set, the Release
workflow uploads the unsigned installer, submits it to SignPath and waits (up to 90 minutes) for you to **approve the
signing request** in SignPath (you get an e-mail). It then checks the Authenticode signature, recomputes
`SHA256SUMS.txt` and the updater's Ed25519 signature from the signed file, tests install and in-place update, and
publishes. Without the variable it publishes an unsigned installer, as before.

Check a downloaded installer:

```powershell
Get-AuthenticodeSignature .\Dictator-Setup-*.exe | Format-List Status, SignerCertificate
```

## SmartScreen reputation

A signature alone doesn't silence SmartScreen on the first day: Microsoft gives reputation to a certificate and to
each file as people download and run them (EV certificates no longer skip this). SignPath Foundation's certificate is
shared by many projects, which helps. Updates installed by Dictator itself are not affected: the in-app updater
downloads the installer without the "downloaded from the internet" mark that triggers the prompt.

When the first signed release is out, remove the "not code-signed yet" notes from the READMEs and
`installer/RELEASE_NOTES.md`.
