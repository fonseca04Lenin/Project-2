// Picks the screen for /app/:view. The frame (nav, tape, search) lives in
// components/shell/Shell.tsx; shared data lives in lib/watchlist, lib/alerts
// and lib/subscription.

import { lazy } from 'react';
import { Navigate, useParams } from 'react-router-dom';

const Overview = lazy(() => import('../views/Overview'));
const Watchlist = lazy(() => import('../views/Watchlist'));
const Markets = lazy(() => import('../views/Markets'));
const AISuite = lazy(() => import('../views/AISuite'));
const AIAssistant = lazy(() => import('../views/AIAssistant'));
const PaperTrading = lazy(() => import('./trading/PaperTrading'));
const WhatsWhat = lazy(() => import('../views/WhatsWhat'));
const Settings = lazy(() => import('../views/Settings'));

export const MARKET_TABS = ['news', 'hot', 'screener', 'intelligence', 'sectors', 'map'] as const;
export type MarketTab = typeof MARKET_TABS[number];

export default function Dashboard() {
    const { view = 'overview' } = useParams();

    switch (view) {
        case 'overview': return <Overview />;
        case 'watchlist': return <Watchlist />;
        case 'markets': return <Navigate to="/app/news" replace />;
        case 'whatswhat': return <Navigate to="/app/hot" replace />;
        case 'news':
        case 'hot':
        case 'screener':
        case 'intelligence':
        case 'sectors':
        case 'map': return <Markets tab={view as MarketTab} />;
        case 'research': return <AISuite />;
        case 'assistant': return <AIAssistant />;
        case 'paper': return <PaperTrading />;
        case 'learn': return <WhatsWhat />;
        case 'settings': return <Settings />;
        default: return <Navigate to="/app/overview" replace />;
    }
}
