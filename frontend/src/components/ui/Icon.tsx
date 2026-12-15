// Inline stroke icons (no icon font needed).

const PATHS: Record<string, string> = {
    bell: 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.9 1.9 0 0 0 3.4 0',
    search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM20 20l-3.5-3.5',
    x: 'M5 5l14 14M19 5 5 19',
    plus: 'M12 5v14M5 12h14',
    check: 'M20 6 9 17l-5-5',
    edit: 'M4 20h4L19 9l-4-4L4 16zM13 7l4 4',
    trash: 'M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3',
    ext: 'M14 4h6v6M20 4l-9 9M18 14v6H4V6h6',
    menu: 'M4 7h16M4 12h16M4 17h16',
    arrowR: 'M5 12h14M13 6l6 6-6 6',
    arrowL: 'M19 12H5M11 6l-6 6 6 6',
    refresh: 'M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7',
    user: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1-4 4-6 8-6s7 2 8 6',
};

export function Icon({ name, size = 18, stroke = 2 }: { name: keyof typeof PATHS | string; size?: number; stroke?: number }) {
    return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke} strokeLinecap="square" aria-hidden="true">
            <path d={PATHS[name] || ''} />
        </svg>
    );
}

export function Logo({ size = 22 }: { size?: number }) {
    return (
        <svg width={size} height={size} viewBox="0 0 22 22" aria-hidden="true">
            <rect width="22" height="22" fill="#2bd46d" />
            <path d="M4 15.5 8.5 10.5l3.5 3 6-7.5" fill="none" stroke="#07120b" strokeWidth="2.6" strokeLinecap="square" />
        </svg>
    );
}
