import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import { Toaster } from 'sonner'
import { ConsoleProvider } from '@/components/console-provider'
import { Layout } from '@/components/layout'
import Login from '@/pages/login'
import Overview from '@/pages/overview'
import Memory from '@/pages/memory'
import Settings from '@/pages/settings'

export default function App() {
  return <BrowserRouter><a className="skip-link" href="#main-content">Skip to content</a><Routes><Route path="/login" element={<Login />} /><Route element={<ConsoleProvider><Layout /></ConsoleProvider>}><Route index element={<Overview />} /><Route path="/memory" element={<Memory />} /><Route path="/settings" element={<Settings />} /><Route path="*" element={<Navigate to="/" replace />} /></Route></Routes><Toaster theme="dark" position="bottom-right" richColors closeButton /></BrowserRouter>
}
