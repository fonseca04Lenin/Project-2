// Plan catalogue and checkout helpers shared by the Plans sheet and /pricing.

import { STRIPE_PRICES } from '../config';
import { billing } from './api';

export interface Plan {
    id: 'free' | 'pro' | 'elite';
    label: string;
    monthly: number;
    yearly: number;
    tagline: string;
    features: { text: string; included: boolean }[];
    monthlyPriceId: string | null;
    yearlyPriceId: string | null;
}

export const PLANS: Plan[] = [
    {
        id: 'free', label: 'Free', monthly: 0, yearly: 0, tagline: 'Explore the platform at no cost.',
        features: [
            { text: '5 AI chat messages a day', included: true },
            { text: 'Watchlist, notes and categories', included: true },
            { text: 'Real-time market data', included: true },
            { text: 'Price alerts', included: true },
            { text: 'Paper trading', included: true },
            { text: 'Morning brief', included: false },
            { text: 'Thesis builder', included: false },
            { text: 'Portfolio health score', included: false },
            { text: 'Sector rotation tracker', included: false },
        ],
        monthlyPriceId: null, yearlyPriceId: null,
    },
    {
        id: 'pro', label: 'Pro', monthly: 12, yearly: 99, tagline: 'For investors who want a real edge.',
        features: [
            { text: '50 AI chat messages a day', included: true },
            { text: 'Everything in Free', included: true },
            { text: 'Morning brief, personalised daily', included: true },
            { text: 'Thesis builder: bull and bear cases', included: true },
            { text: 'Portfolio health score and grade', included: true },
            { text: 'Sector rotation tracker', included: true },
            { text: 'AI insight on every stock page', included: true },
            { text: '7-day free trial', included: true },
        ],
        monthlyPriceId: STRIPE_PRICES.PRO_MONTHLY, yearlyPriceId: STRIPE_PRICES.PRO_YEARLY,
    },
    {
        id: 'elite', label: 'Elite', monthly: 24, yearly: 199, tagline: 'Unlimited AI. No ceiling.',
        features: [
            { text: 'Unlimited AI chat messages', included: true },
            { text: 'Everything in Pro', included: true },
            { text: 'Priority AI processing', included: true },
            { text: 'Early access to new features', included: true },
            { text: 'Premium support', included: true },
        ],
        monthlyPriceId: STRIPE_PRICES.ELITE_MONTHLY, yearlyPriceId: STRIPE_PRICES.ELITE_YEARLY,
    },
];

/** Starts Stripe checkout, or opens the billing portal for the current plan. Returns an error message or null. */
export async function startCheckout(plan: Plan, cycle: 'monthly' | 'yearly', currentTier: string | undefined): Promise<string | null> {
    if (plan.id === 'free') {
        if (currentTier && currentTier !== 'free') return openPortal();
        return null;
    }
    if (currentTier === plan.id) return openPortal();
    const priceId = cycle === 'yearly' ? plan.yearlyPriceId : plan.monthlyPriceId;
    if (!priceId) return 'Pricing is not configured. Please contact support.';
    try {
        const { checkout_url } = await billing.createCheckout(priceId);
        if (checkout_url) { window.location.href = checkout_url; return null; }
        return 'Could not start checkout.';
    } catch (e: any) {
        return e?.message || 'Network error. Please try again.';
    }
}

export async function openPortal(): Promise<string | null> {
    try {
        const { portal_url } = await billing.portal();
        if (portal_url) { window.location.href = portal_url; return null; }
        return 'Could not open the billing portal.';
    } catch (e: any) {
        return e?.message || 'Could not open the billing portal.';
    }
}
