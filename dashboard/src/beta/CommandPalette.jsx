import { useState, useMemo } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { AnimatePresence } from 'motion/react';
import {
  Search, Scissors, Captions, LayoutGrid, Library, Wand2,
  Globe, ArrowRight, Sparkles, Command, X
} from 'lucide-react';

export default function CommandPalette({
  open,
  onOpenChange,
  changeView,
  onStartTopic
}) {
  const [query, setQuery] = useState('');

  const ACTIONS = [
    { id: 'faceless', title: 'Create Faceless Video', category: 'Creation', icon: Captions, view: 'faceless' },
    { id: 'studio', title: 'Create Clips from Video / YouTube', category: 'Creation', icon: Scissors, view: 'studio' },
    { id: 'ranking', title: 'Create Countdown / Ranking Video', category: 'Creation', icon: LayoutGrid, view: 'ranking' },
    { id: 'exports', title: 'View Finished Exports & Library', category: 'Navigation', icon: Library, view: 'exports' },
    { id: 'tools', title: 'Explore All Tools & Formats', category: 'Navigation', icon: Wand2, view: 'tools' },
    { id: 'landing', title: 'Open Product Landing Page', category: 'Navigation', icon: Globe, href: '#landing' },
  ];

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return ACTIONS;
    return ACTIONS.filter(item =>
      item.title.toLowerCase().includes(q) ||
      item.category.toLowerCase().includes(q)
    );
  }, [query]);

  const selectItem = (item) => {
    onOpenChange(false);
    setQuery('');
    if (item.href) {
      window.location.hash = item.href;
    } else if (item.view) {
      changeView(item.view);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && query.trim()) {
      if (filtered.length > 0) {
        selectItem(filtered[0]);
      } else if (onStartTopic) {
        onOpenChange(false);
        onStartTopic(query.trim());
        setQuery('');
      }
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="command-backdrop" />
        <Dialog.Content className="command-modal" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">Command Palette</Dialog.Title>
          <div className="command-input-row">
            <Search size={18} className="command-search-icon" />
            <input
              type="text"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="Type a command or video topic..."
              className="command-input"
            />
            <span className="command-esc-badge" onClick={() => onOpenChange(false)}>
              ESC
            </span>
          </div>

          <div className="command-list" role="listbox">
            {query.trim() && (
              <div
                className="command-item command-item--quickstart"
                onClick={() => {
                  onOpenChange(false);
                  if (onStartTopic) onStartTopic(query.trim());
                  setQuery('');
                }}
              >
                <div className="command-item__icon command-item__icon--ai">
                  <Sparkles size={16} />
                </div>
                <div className="command-item__body">
                  <strong>Create short: &ldquo;{query.trim()}&rdquo;</strong>
                  <small>Generate a faceless video draft instantly</small>
                </div>
                <ArrowRight size={14} className="command-item__arrow" />
              </div>
            )}

            {filtered.map((item) => {
              const Icon = item.icon;
              return (
                <div
                  key={item.id}
                  className="command-item"
                  role="option"
                  aria-selected={false}
                  onClick={() => selectItem(item)}
                >
                  <div className="command-item__icon">
                    <Icon size={16} />
                  </div>
                  <div className="command-item__body">
                    <strong>{item.title}</strong>
                    <small>{item.category}</small>
                  </div>
                  <ArrowRight size={14} className="command-item__arrow" />
                </div>
              );
            })}

            {!filtered.length && !query.trim() && (
              <div className="command-empty">
                No matching actions found
              </div>
            )}
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
