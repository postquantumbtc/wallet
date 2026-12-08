// Uses the same transaction serialization and signature hash as the bundled node.
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <streams.h>
#include <openssl/core_names.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/pkcs12.h>
#include <openssl/sha.h>
#include <algorithm>
#include <array>
#include <cstring>
#include <memory>
#include <string_view>

using Byte = unsigned char;
template<class T, auto Free> struct Cleanup { void operator()(T* p) const { Free(p); } };
template<class T, auto Free> using Owned = std::unique_ptr<T, Cleanup<T, Free>>;

static int password_callback(char* out, int size, int, void* context)
{
    auto pass = *static_cast<std::string_view*>(context);
    if (pass.size() > static_cast<size_t>(size)) return -1;
    std::memcpy(out, pass.data(), pass.size());
    return static_cast<int>(pass.size());
}

static EVP_PKEY* checked_pair(EVP_PKEY* key)
{
    if (key && EVP_PKEY_is_a(key, "ML-DSA-87")) {
        Owned<EVP_PKEY_CTX, EVP_PKEY_CTX_free> ctx{EVP_PKEY_CTX_new_from_pkey(nullptr, key, nullptr)};
        if (ctx && EVP_PKEY_pairwise_check(ctx.get()) == 1) return key;
    }
    EVP_PKEY_free(key);
    return nullptr;
}

extern "C" EVP_PKEY* qw_raw(Byte* data, int len)
{
    if (len != 32 && len != 4896) return nullptr;
    Owned<EVP_PKEY_CTX, EVP_PKEY_CTX_free> ctx{EVP_PKEY_CTX_new_from_name(nullptr, "ML-DSA-87", nullptr)};
    const char* field = len == 32 ? OSSL_PKEY_PARAM_ML_DSA_SEED : OSSL_PKEY_PARAM_PRIV_KEY;
    OSSL_PARAM params[]{OSSL_PARAM_construct_octet_string(field, data, len), OSSL_PARAM_construct_end()};
    EVP_PKEY* key = nullptr;
    if (!ctx || EVP_PKEY_fromdata_init(ctx.get()) != 1 ||
        EVP_PKEY_fromdata(ctx.get(), &key, EVP_PKEY_KEYPAIR, params) != 1) {
        EVP_PKEY_free(key);
        return nullptr;
    }
    return checked_pair(key);
}

extern "C" EVP_PKEY* qw_decode(const Byte* data, int len, const char* password, int passlen)
{
    std::string_view pass{password, static_cast<size_t>(passlen)};
    EVP_PKEY* key = nullptr;
    if (std::string_view(reinterpret_cast<const char*>(data), len).starts_with("-----BEGIN ")) {
        Owned<BIO, BIO_free> bio{BIO_new_mem_buf(data, len)};
        if (bio) key = PEM_read_bio_PrivateKey(bio.get(), nullptr, password_callback, &pass);
    } else {
        const Byte* pos = data;
        Owned<PKCS8_PRIV_KEY_INFO, PKCS8_PRIV_KEY_INFO_free> info{d2i_PKCS8_PRIV_KEY_INFO(nullptr, &pos, len)};
        if (!info) {
            pos = data;
            Owned<X509_SIG, X509_SIG_free> encrypted{d2i_X509_SIG(nullptr, &pos, len)};
            if (encrypted) info.reset(PKCS8_decrypt(encrypted.get(), password, passlen));
        }
        if (info && pos == data + len) key = EVP_PKCS82PKEY(info.get());
    }
    return checked_pair(key);
}

extern "C" void qw_free(EVP_PKEY* key) { EVP_PKEY_free(key); }

extern "C" int qw_public(EVP_PKEY* key, Byte* out)
{
    size_t len = 2592;
    return EVP_PKEY_get_octet_string_param(key, OSSL_PKEY_PARAM_PUB_KEY, out, len, &len) && len == 2592;
}

extern "C" int qw_encrypt(EVP_PKEY* key, const char* password, int passlen, Byte* out, int capacity)
{
    Owned<PKCS8_PRIV_KEY_INFO, PKCS8_PRIV_KEY_INFO_free> info{EVP_PKEY2PKCS8(key)};
    if (!info) return 0;
    Owned<X509_SIG, X509_SIG_free> encrypted{PKCS8_encrypt(-1, EVP_aes_256_cbc(), password, passlen,
                                                         nullptr, 16, 600000, info.get())};
    if (!encrypted || i2d_X509_SIG(encrypted.get(), nullptr) > capacity) return 0;
    return i2d_X509_SIG(encrypted.get(), &out);
}

extern "C" int qw_sign(EVP_PKEY* key, const Byte* raw, int rawlen, const Byte* prev, int prevlen,
                       Byte* out, int capacity)
{
    try {
        DataStream wire{std::span(raw, rawlen)}, prevouts{std::span(prev, prevlen)};
        CMutableTransaction tx;
        std::vector<CTxOut> coins;
        wire >> TX_NO_WITNESS(tx);
        prevouts >> coins;
        if (!wire.empty() || !prevouts.empty() || tx.vin.empty() || coins.size() != tx.vin.size()) return 0;
        std::vector<Byte> pub(2592), digest(SHA256_DIGEST_LENGTH);
        if (!qw_public(key, pub.data())) return 0;
        SHA256(pub.data(), pub.size(), digest.data());
        const auto script = CScript() << OP_2 << digest;
        for (const auto& coin : coins) if (coin.scriptPubKey != script || coin.nValue < 0) return 0;
        PrecomputedTransactionData cache;
        cache.Init(tx, std::move(coins), true);
        for (unsigned int i = 0; i < tx.vin.size(); ++i) {
            uint256 hash;
            if (!SignatureHashMLDSA87(hash, tx, i, SIGHASH_DEFAULT, cache)) return 0;
            Owned<EVP_MD_CTX, EVP_MD_CTX_free> ctx{EVP_MD_CTX_new()};
            std::vector<Byte> sig(4627);
            size_t len = sig.size();
            if (!ctx || EVP_DigestSignInit_ex(ctx.get(), nullptr, nullptr, nullptr, nullptr, key, nullptr) != 1 ||
                EVP_DigestSign(ctx.get(), sig.data(), &len, hash.begin(), hash.size()) != 1 || len != sig.size()) return 0;
            tx.vin[i].scriptWitness = CScriptWitness{{std::move(sig), pub}};
        }
        DataStream result;
        result << TX_WITH_WITNESS(tx);
        if (result.size() > static_cast<size_t>(capacity)) return 0;
        std::memcpy(out, result.data(), result.size());
        return static_cast<int>(result.size());
    } catch (const std::exception&) {
        return 0;
    }
}
