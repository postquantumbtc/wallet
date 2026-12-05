# QBIT Wallet

Select **Create wallet** and keep the 24 recovery words in order. Select **I’ve saved my words** to see your receiving address and balance. Mainnet opens first. **View Chernobyl testnet** shows the testnet address and balance for the same words. You can also start on [Chernobyl](https://wallet.postquantumbtc.org/?network=chernobyl). The page keeps the words in memory for the current session. [Live wallet](https://wallet.postquantumbtc.org/)

## Development

Install with `bun install --frozen-lockfile`. Use `bun run dev` for the interface, `bun run lint` for type checking, and `bun run test` for address and recovery vectors. Build with `bun run build` followed by `docker build -t qbit-wallet .`. The container listens on port 8080.

Configure the private Core service using `QBIT_MAIN_RPC_{HOST,PORT,USER,PASSWORD}` and `QBIT_CHERNOBYL_RPC_{HOST,PORT,USER,PASSWORD}`. Only a public key commitment reaches the server. Core imports its descriptor and returns the matching address and balances. The public endpoints are `POST /api/v1/{network}/wallets` with a single hex `commitment` property and `GET /api/v1/{network}/wallets/{commitment}`. [Core integration](https://github.com/postquantumbtc/qbitcoin/blob/main/doc/qbitcoin-integration.md)

For compatibility with existing QBIT keys, the 24 English BIP39 words encode the 32 bytes previously shown as a hexadecimal recovery seed. To recover the key, decode the words to entropy and pass those bytes to ML-DSA-87 key generation. The implementation and test vector are in `src/crypto/qbitcoin.ts` and `src/crypto/qbitcoin.test.ts`.

The interface bundles the [QBIT Explorer stylesheet and DM Sans font](https://github.com/postquantumbtc/explorer/tree/main/web) locally. The font license is in `public/fonts/OFL.txt`.
