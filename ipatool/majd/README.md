# ipatool 2.8.2 Windows compatibility build

- Project: https://github.com/majd/ipatool
- Base version: v2.8.2, Windows AMD64, MIT license (see LICENSE).
- Release: https://github.com/majd/ipatool/releases/tag/v2.8.2
- Download: https://github.com/majd/ipatool/releases/download/v2.8.2/ipatool-2.8.2-windows-amd64.tar.gz
- Archive SHA-256: `20f7fdcb7a819ebfc16ce316ed5a92173a1da37dbaf6db561dadad1aa37b4db7`
- Executable SHA-256: `d7c10a96197ab18bcf3ccbdebfa7621899a076d9de7aaab7a627ef4575ff639c`
- Pinned Windows AMD64 compatible engine SHA-256: `48c9a86900d3b2d98960e588b65c4d2d7d4766a32964b6315ed91daf70d7e554`

The official binary above is a reference, not the bundled executable. The
bundled executable is built from the pinned official v2.8.2 source archive
(SHA-256 `7c560dc530f3c3308d09383ea7227fbed426c99db8e3c6c6420d00b08042240b`)
with the private-root replacement `ipatool/compat/http_client.go`, a bundled
134-region storefront baseline and two exact source anchors: seed the production
client's region map, and emit non-secret storefront/country metadata in auth
login/info JSON. `build_engine.py` and consent_guard.py record every integration change. Unknown
IDs still use upstream dynamic discovery; neither account permissions nor
credentials are inferred from the GUI, email address or network location.

The private-root replacement embeds the public Apple Root CA, pins SHA-256
`b0b1730ecbc7ff4505142c49f1295e6eda6bcaed7e2c68c5be91b5a11001f024`, and
adds it only to the authentication HTTP client's private certificate pool when
required. There are no certificate-store writes, administrator prompts,
disabled TLS checks, or changes to the authentication protocol. This removes
the first-login dependency on Apple's root-certificate URL returning HTTP 200.

`ipatool/compat/storefronts.json` is the offline baseline from the MIT-licensed
https://github.com/majd/ipatool/blob/v2.7.0/pkg/appstore/storefront.go . The engine
and GUI share this resource. A signed-in account's actual `storeFront` is the
authority, including numeric suffix normalization; an unknown ID is never
silently assigned to US/CN. Known IDs do not depend on `availableStoreFronts`.

`python prepare_engine.py` reproduces this build using `build_engine.py` before source runs/builds
and is not committed to Git. Packaged releases already contain it. This avoids
keeping duplicate large third-party executables in the source repository.
This replaces the old Kosthi/ipatool-rs backend; it is not the abandoned
independent Python authentication implementation.

The official engine handles signed Apple authentication, phone-number Apple
IDs, 2FA, version discovery/metadata, free licenses and IPA downloads. The GUI
uses its non-interactive JSON interface and iPhone platform, not its MCP server
or other-platform commands. No browser or third-party signing service is used.

The build uses pinned Go 1.27.4, source/Go archive hashes, deterministic flags,
Go module checksums, the private-certificate tests and final executable hash.
All compatibility overlays are normalized to UTF-8/LF before compiling,
including the embedded storefront JSON, independently of Git checkout settings.
If the exact toolchain is unavailable, it is downloaded into the temporary
build workspace only, not installed globally. End users need no build tools.

Credentials/cookies live in a unique per-launch state directory with a random
keychain passphrase; they are deleted on normal exit. Runtime assets use a
separate persistent cache. If no verified local seed is available, upstream
downloads its pinned modern Apple frameworks and Unicorn runtime on first use and verifies
their hashes. The GUI does not import Python Unicorn or require its wheel.

Apple decides whether to issue a trusted-device prompt. Clearing local sessions
prevents local remembered login, but cannot force Apple's server to request 2FA.

2.8.2 includes the 2.8.0 local Anisette/provisioning authentication changes,
modern store operations, dynamic storefront discovery, delisted-app recovery
and internal parallel download streams. The GUI preserves Anisette state for
the matching code continuation, not across sign-out or application exits.

## Consent safeguard

Pinned upstream commit: 7631460acbec5f9c45cb36cde95f35e060ea7f91. The GUI will not purchase a license when listing or downloading; the adapter rejects acquisition requests. The compatibility engine returns a manual review error on a terms prompt without sending any agreement or retrying the purchase. Use the official App Store to review the terms and obtain the app yourself. Existing binary integrity, app-private CA and storefront checks remain in place. The upstream archive is a provenance reference only; the GUI must reject it as a bundled engine.

The packaged offline self-test checks the engine version and digest, not a real Apple account, 2FA exchange, acquisition, or download.
