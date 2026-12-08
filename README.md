# QBIT Wallet

Qbitcoin Wallet for Mac runs a private local Core node on Mainnet or Aden. The universal installer supports Intel and Apple silicon on macOS 15 or later. [Download for macOS](https://github.com/postquantumbtc/wallet/releases/latest/download/Qbitcoin-Wallet-macOS-universal.dmg) · [SHA-256 checksum](https://github.com/postquantumbtc/wallet/releases/latest/download/SHA256SUMS) · [Desktop guide](macos/README.md)

Choose **Mainnet** or **Aden testnet**, select **Create wallet**, and save the 24 recovery words in order. Select **I’ve saved my words**, then use your copy to choose the words at three randomly selected positions. **Verify words** opens your receiving address and balance on the chosen network when all three match. **Back to words** shows the same phrase again. The words and your answers stay in your browser. [Live wallet](https://wallet.postquantumbtc.org/)

A Mainnet or Aden receiving address can collect mining rewards from block 2 onward. Block 1 pays the corresponding network reserve. Anyone with the supported Apple Neural Engine worker can mine to their address. [Core mining instructions](https://github.com/postquantumbtc/qbitcoin#mine-with-apple-neural-engine)

Mainnet is selected by default. The Aden link opens the wallet with **Aden testnet** selected. After verification, **View Aden testnet** or **View Mainnet** shows the other network’s address and balance for the same recovery words. [Open the wallet on Aden](https://wallet.postquantumbtc.org/?network=aden)

## Development

Install with `bun install --frozen-lockfile`. Use `bun run dev` for the interface, `bun run lint` for type checking, and `bun run test` for address and recovery vectors. Build with `bun run build` followed by `docker build -t qbit-wallet .`. The container listens on port 8080.

Configure the private Core service using `QBIT_MAIN_RPC_{HOST,PORT,USER,PASSWORD}` and `QBIT_ADEN_RPC_{HOST,PORT,USER,PASSWORD}`. Only a public key commitment reaches the server. Core imports its descriptor and returns the matching address and balances. The public endpoints are `POST /api/v1/{network}/wallets` with a single hex `commitment` property and `GET /api/v1/{network}/wallets/{commitment}`. [Core integration](https://github.com/postquantumbtc/qbitcoin/blob/main/doc/qbitcoin-integration.md)

For compatibility with existing QBIT keys, the 24 English BIP39 words encode the 32 bytes previously shown as a hexadecimal recovery seed. To recover the key, decode the words to entropy and pass those bytes to ML-DSA-87 key generation. The implementation and test vector are in `src/crypto/qbitcoin.ts` and `src/crypto/qbitcoin.test.ts`.

The interface bundles the [QBIT Explorer stylesheet and DM Sans font](https://github.com/postquantumbtc/explorer/tree/main/web) locally. The font license is in `public/fonts/OFL.txt`.
