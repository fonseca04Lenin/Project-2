import { lazy, Suspense } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { AuthProvider } from './lib/auth';
import { NotificationHost } from './lib/notifications';
import { SubscriptionProvider } from './lib/subscription';
import { WatchlistProvider } from './lib/watchlist';
import { AlertsProvider } from './lib/alerts';
import { StockDetailsModal } from './components/modals/StockDetailsModal';
import { UpgradeModal } from './components/modals/UpgradeModal';
import Shell from './components/shell/Shell';

const LandingPage = lazy(() => import('./pages/LandingPage'));
const PricingPage = lazy(() => import('./pages/PricingPage'));
const StockDetailsPage = lazy(() => import('./pages/StockDetailsPage'));
const CompanyNetworkPage = lazy(() => import('./pages/CompanyNetworkPage'));
const Dashboard = lazy(() => import('./components/Dashboard'));

function Fallback() {
    return (
        <div style={{ minHeight: '50vh', display: 'grid', placeItems: 'center' }}>
            <span className="spin" aria-label="Loading" />
        </div>
    );
}

export default function App() {
    return (
        <BrowserRouter>
            <AuthProvider>
                <SubscriptionProvider>
                    <WatchlistProvider>
                        <AlertsProvider>
                            <Suspense fallback={<Fallback />}>
                                <Routes>
                                    <Route path="/" element={<LandingPage />} />
                                    <Route path="/pricing" element={<PricingPage />} />
                                    <Route element={<Shell />}>
                                        <Route path="/stock/:symbol" element={<Suspense fallback={<Fallback />}><StockDetailsPage /></Suspense>} />
                                        <Route path="/stock/:symbol/network" element={<Suspense fallback={<Fallback />}><CompanyNetworkPage /></Suspense>} />
                                        <Route path="/app" element={<Navigate to="/app/overview" replace />} />
                                        <Route path="/app/:view" element={<Suspense fallback={<Fallback />}><Dashboard /></Suspense>} />
                                    </Route>
                                    <Route path="*" element={<Navigate to="/" replace />} />
                                </Routes>
                            </Suspense>
                            <StockDetailsModal />
                            <UpgradeModal />
                            <NotificationHost />
                        </AlertsProvider>
                    </WatchlistProvider>
                </SubscriptionProvider>
            </AuthProvider>
        </BrowserRouter>
    );
}
