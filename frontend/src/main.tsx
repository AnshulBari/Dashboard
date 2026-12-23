import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from './App'
import { ApiError } from './lib/api'
import { setupPublicQueryCache } from './lib/publicQueryCache'
import './fonts.css'
import './index.css'
import './crease.css'
import './scorecard.css'

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000, // 5 minutes - historical data is stable
      // Retain visited pages so back navigation can render cached content at
      // once. Freshness is still controlled by staleTime and catalog revisions.
      gcTime: 60 * 60 * 1000,
      retry: (failureCount, error) => {
        if (error instanceof ApiError && error.status >= 400 && error.status < 500
          && error.status !== 408 && error.status !== 429) return false
        return failureCount < 2
      },
      refetchOnWindowFocus: false,
      refetchOnReconnect: true,
    },
  },
})

const publicCache = setupPublicQueryCache(queryClient)
if (import.meta.hot) import.meta.hot.dispose(publicCache.dispose)

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
)
