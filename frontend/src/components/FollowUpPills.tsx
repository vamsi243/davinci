import React from 'react';
import { CornerDownRight } from 'lucide-react';
import type { FollowUpPrompt } from '../types/agui';

interface FollowUpPillsProps {
  items: FollowUpPrompt[];
  onSelect: (prompt: string) => void;
  disabled?: boolean;
}

export const FollowUpPills: React.FC<FollowUpPillsProps> = ({
  items,
  onSelect,
  disabled = false,
}) => {
  if (!items || items.length === 0) return null;

  return (
    <div className="mt-4 flex flex-wrap gap-2">
      {items.map((item) => (
        <button
          key={item.label}
          type="button"
          disabled={disabled}
          onClick={() => onSelect(item.prompt)}
          className="inline-flex items-center gap-1.5 rounded-lg bg-surface px-3 py-1.5 text-xs font-medium text-ink border border-subtle hover:border-accent/60 hover:text-accent disabled:opacity-40 transition-colors"
        >
          <CornerDownRight className="h-3.5 w-3.5 text-muted" />
          <span>{item.label}</span>
        </button>
      ))}
    </div>
  );
};
