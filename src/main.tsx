import {createRoot} from 'react-dom/client';
import App from './App.tsx';
import './index.css';

createRoot(document.getElementById('root')!).render(
  window.isSecureContext ? <App /> : <main className="mx-auto max-w-xl p-8">
    <h1 className="text-2xl font-bold">Qbitcoin Wallet</h1>
    <p className="mt-3">Use the secure site to create your wallet.</p>
    <a className="text-blue-700 underline" href="https://wallet.postquantumbtc.org/">Open secure wallet</a>
  </main>
);
