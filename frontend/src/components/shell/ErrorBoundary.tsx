// Keeps one failing screen from blanking the whole app.

import { Component, ReactNode } from 'react';

export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
    state = { error: null as Error | null };

    static getDerivedStateFromError(error: Error) { return { error }; }

    componentDidCatch(error: Error) { console.error('Screen crashed:', error); }

    render() {
        if (!this.state.error) return this.props.children;
        return (
            <div className="view"><div className="wrap">
                <div className="page-head"><h1>Something broke.</h1></div>
                <p className="empty">This screen hit an error. <button className="link" onClick={() => window.location.reload()}>Reload</button> or <a className="link" href="/app/overview">go home</a>.</p>
                <p className="faint m xs">{this.state.error.message}</p>
            </div></div>
        );
    }
}
