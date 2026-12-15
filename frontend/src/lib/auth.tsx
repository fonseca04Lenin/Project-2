// Auth context. Replaces the legacy `window.AppAuth` facade. Shape is
// deliberately close to it so migrated components only need to swap
// `window.AppAuth.useAuth()` for `useAuth()` from this module.

import { createContext, useContext, useEffect, useState, ReactNode } from 'react';
import { firebase, firebaseAuth } from './firebase';
import type { FirebaseUser } from './firebase';
import { API_BASE_URL } from '../config';

interface AuthState {
    authReady: boolean;
    currentUser: FirebaseUser | null;
}

const AuthContext = createContext<AuthState>({ authReady: false, currentUser: null });

export function AuthProvider({ children }: { children: ReactNode }) {
    const [state, setState] = useState<AuthState>({ authReady: false, currentUser: null });

    useEffect(() => {
        if (!firebaseAuth) {
            setState({ authReady: true, currentUser: null });
            return;
        }
        const unsub = firebaseAuth.onAuthStateChanged((user) => {
            setState({ authReady: true, currentUser: user });
        });
        return () => unsub();
    }, []);

    return <AuthContext.Provider value={state}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
    return useContext(AuthContext);
}

export function getCurrentUser(): FirebaseUser | null {
    return firebaseAuth?.currentUser ?? null;
}

export function isReady(): boolean {
    return firebaseAuth !== null;
}

export function getClient(): firebase.auth.Auth | null {
    return firebaseAuth;
}

/**
 * Returns auth headers for backend calls. Falls back to the currently
 * signed-in user if none is passed. Returns an empty object for anonymous
 * callers so public endpoints still work.
 */
export async function getAuthHeaders(user?: FirebaseUser | null): Promise<Record<string, string>> {
    const u = user ?? firebaseAuth?.currentUser ?? null;
    if (!u) return {};
    try {
        const token = await u.getIdToken();
        return {
            Authorization: `Bearer ${token}`,
            'X-User-ID': u.uid,
        };
    } catch (err) {
        console.error('getAuthHeaders failed:', err);
        return {};
    }
}

export async function signOut(): Promise<void> {
    if (!firebaseAuth) return;
    await firebaseAuth.signOut();
    try {
        await fetch(`${API_BASE_URL}/api/auth/logout`, {
            method: 'POST',
            credentials: 'include',
        });
    } catch (err) {
        console.warn('backend logout failed (local sign-out succeeded):', err);
    }
}

// Server-side session login — exchanges a Firebase ID token for a Flask-Login
// session cookie. Call this after Firebase sign-in so cookie-authed endpoints
// (watchlist, alerts, etc.) accept subsequent requests.
export async function serverLogin(idToken: string, isGoogleSignIn = false): Promise<{
    ok: boolean;
    needsUsername?: boolean;
    user?: { id: string; name: string; email: string; username?: string | null };
    error?: string;
}> {
    try {
        const res = await fetch(`${API_BASE_URL}/api/auth/login`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({ idToken, isGoogleSignIn }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return { ok: false, error: data.error || `HTTP ${res.status}` };
        return {
            ok: true,
            needsUsername: !!data.needsUsername,
            user: data.user,
        };
    } catch (err) {
        return { ok: false, error: (err as Error).message };
    }
}

export async function serverRegister(name: string, email: string, idToken: string): Promise<{
    ok: boolean;
    user?: { id: string; name: string; email: string };
    error?: string;
}> {
    try {
        const res = await fetch(`${API_BASE_URL}/api/auth/register`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({ name, email, idToken }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return { ok: false, error: data.error || `HTTP ${res.status}` };
        return { ok: true, user: data.user };
    } catch (err) {
        return { ok: false, error: (err as Error).message };
    }
}

export async function serverSetUsername(idToken: string, username: string): Promise<{
    ok: boolean;
    user?: { id: string; name: string; email: string; username: string };
    error?: string;
}> {
    try {
        const res = await fetch(`${API_BASE_URL}/api/auth/set-username`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'include',
            body: JSON.stringify({ idToken, username }),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) return { ok: false, error: data.error || `HTTP ${res.status}` };
        return { ok: true, user: data.user };
    } catch (err) {
        return { ok: false, error: (err as Error).message };
    }
}
