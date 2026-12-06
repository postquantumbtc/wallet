import {createRoot} from 'react-dom/client';
import App from './App.tsx';
import './index.css';

createRoot(document.getElementById('root')!).render(
  window.isSecureContext ? <App /> : <main className="wrap" id="main" tabIndex={-1}>
    <section className="panel wallet-content">
      <h1>Qbitcoin Wallet</h1>
      <p className="intro">Use the secure site to create your wallet.</p>
      <a className="text-button" href="https://wallet.postquantumbtc.org/">Open secure wallet</a>
    </section>
  </main>
);
