import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { App, Providers } from './app'
import '@fontsource-variable/nunito'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <Providers><BrowserRouter><App /></BrowserRouter></Providers>,
)
