# Qbitcoin Wallet for Mac

Open the disk image, drag **Qbitcoin Wallet** to Applications and open the app. It supports Intel and Apple silicon Macs running macOS 15 or later. This build is ad hoc signed. If Gatekeeper asks you to verify the app, compare the disk image with the supplied SHA256SUMS before using **Open Anyway** in System Settings.

## Getting started

Choose **Mainnet** for QBIT or **Aden testnet** for test QBIT. The app starts its bundled Qbitcoin Core v3.0.0 node and peer bridge. **Connecting** waits for a peer, **Syncing** checks the chain or scans your wallet, and **Ready** permits payments. Closing the window lets synchronization continue. Click the Dock icon to reopen it. **Quit Qbitcoin Wallet** stops its node.

Choose **Create wallet**, enter a name and wallet password, and save the 24 English recovery words in order. Use your saved copy to verify three positions. The words recreate the web wallet's receiving address, including its change, on the selected network. To use the same words on the other network, select that network and restore them there.

The welcome screen and the wallet toolbar both offer **Create wallet** and **Restore wallet**. Select a wallet in the toolbar, then choose **Manage** to rename it or save a backup.

## Recovery and backups

- **Restore wallet → Recovery words** opens a wallet from its 24 words. Choose a new local password.
- **Restore wallet → Private key** opens a fixed-address wallet on the selected network. Choose **Enter key** to paste a hexadecimal ML-DSA-87 seed or expanded private key, or a PKCS#8 PEM private key. Choose **Key file** to open a raw, hexadecimal, PEM or DER file. A raw seed is 32 bytes and an expanded private key is 4,896 bytes. Enter the original key password if encrypted, then choose a wallet password for this Mac. Change returns to the restored address.
- **Restore wallet → Wallet backup file** opens a Qbitcoin Wallet backup or a Core wallet file in a separate local copy. Enter its existing password, or choose a password for an unencrypted Core backup. Leave the password empty for a watch-only backup. Earlier recognized Qbitcoin network identities trigger a scan of the current chain.
- **Manage → Back up wallet** saves a Core wallet as a `.dat` file with its receiving and change descriptors. For a fixed-address wallet it saves the password-encrypted PKCS#8 key in a `.pem` file with its network and public key commitment.

Keep the recovery words, private key or backup file appropriate for each wallet. Encrypted backups require their password. Store backups somewhere private. Wallet files and node data live under the current user's Application Support folder in **Qbitcoin Wallet**.

## Receive, send and track QBIT

**Receive** displays the full address and a QR code containing that address. **Spendable balance** uses safe, unlocked outputs. Incoming pending payments and maturing mining rewards have separate balances. A watch-only wallet shows its history and cannot sign.

In **Send**, enter the recipient address or choose **Use saved swap address**. To save or replace the swap address for this network, enter it and choose **Save as swap address**. To delete it, select the saved address and choose **Remove saved swap address**. Review the network, full recipient address, amount, fee and remaining balance. Enter the wallet password and choose **Confirm and send**. A payment to your own address returns the amount to your wallet and costs the network fee.

The app checks the signed payment with Core before broadcast. After an interrupted broadcast, it checks the transaction ID and retries the same signed payment. Select **View in Explorer** in the transaction history to open that network's public transaction page in your browser.

## Build and test

Build on a Mac with Xcode, CMake, Ninja, Homebrew Boost, Node, Bun, Python 3.12 or newer, uv, and support for both build architectures. Keep the Qbitcoin Core repository alongside the wallet repository or pass its location with `--core`. Run the build from the wallet repository. Use `--output DIRECTORY` to choose a different release directory.

```sh
bun install --frozen-lockfile
bun run lint
bun run test
python3.12 macos/package.py
cd macos/dist
shasum -a 256 -c SHA256SUMS
```

The app, Core, signer and wallet service run natively on both Intel and Apple silicon. The packager builds Core and the local signer from a pinned Core commit and checksum-verified OpenSSL source. It bundles the upstream peer bridge, its Python runtime, WebSockets dependency and certificate store. It checks both architectures of each native library embedded in the wallet service, the disk image signature and the signed application inside the mounted DMG.

The UI tests start a fresh profile, create and restore wallets, decode the displayed QR, connect to Mainnet and Aden, and reopen the saved profile. Run them from the wallet repository after packaging.

```sh
python3 macos/tests/ui.py arm64
python3 macos/tests/ui.py x86_64
```

To verify the installed application itself, run `python3 macos/tests/installed.py` on each kind of Mac. This mounts the DMG, copies and verifies the signed bundle, starts it in a temporary home, checks the architecture of the running app, wallet service and Core, and checks that the app restarts its local node after a disconnection. Use `--dmg FILE` or the UI test's `--app PATH` to test a specific build.

The payment and recovery tests use two loopback-only regtest nodes and disposable keys. Build the pinned Core with `-DBUILD_TESTS=ON` to enable regtest, then supply that executable and OpenSSL 3.5 or newer. On Apple silicon, for example, run the following command with the two paths set for your installation.

```sh
macos/build/runtime-arm64/bin/python macos/tests/regtest.py \
  --qbitd "$QBIT_REGTEST_DAEMON" --openssl "$OPENSSL_MLDSA" \
  --signer macos/build/signer-arm64.dylib
```
