import { NetworkId, WalletId, WalletManager, WalletProvider } from '@txnlab/use-wallet-react'
import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App'
import { NETWORK } from './launcher'
import './styles.css'

const manager = new WalletManager({
  wallets: [WalletId.PERA, WalletId.DEFLY, WalletId.LUTE, ...(NETWORK === 'localnet' ? [WalletId.KMD] : [])],
  defaultNetwork: NETWORK === 'mainnet' ? NetworkId.MAINNET : NETWORK === 'localnet' ? NetworkId.LOCALNET : NetworkId.TESTNET,
})

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <WalletProvider manager={manager}>
      <App />
    </WalletProvider>
  </React.StrictMode>,
)
