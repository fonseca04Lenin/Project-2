// Sage AI screen: the chat at full width.

import AIChat from '../components/chat/AIChat';

export default function AIAssistant() {
    return (
        <div className="view" style={{ paddingBottom: 0 }}>
            <div className="wrap"><AIChat /></div>
        </div>
    );
}
