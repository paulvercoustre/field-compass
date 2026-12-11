import React, { useEffect, useRef, useState } from 'react';
import Button from './Button';

interface CopyBlockProps {
  text: string;
  /** What the button copies, for screen readers: "Copy the address". */
  label: string;
  /** Code, or an address: in a fixed-width font. */
  mono?: boolean;
}

/** Text to take elsewhere, with a button that copies it. */
const CopyBlock: React.FC<CopyBlockProps> = ({ text, label, mono = false }) => {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = () => {
    navigator.clipboard
      ?.writeText(text)
      .then(() => {
        setCopied(true);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setCopied(false), 1500);
      })
      .catch(() => {});
  };

  return (
    <div className="flex items-start gap-3 rounded-md border border-gray-200 bg-white p-2 pl-3 dark:border-gray-700 dark:bg-gray-950/40">
      <p
        className={`min-w-0 flex-1 whitespace-pre-wrap py-1 text-gray-900 [overflow-wrap:anywhere] dark:text-gray-100 ${
          mono ? 'font-mono text-xs leading-5' : 'text-sm'
        }`}
      >
        {text}
      </p>
      <Button size="sm" aria-label={copied ? 'Copied' : label} onClick={copy}>
        {copied ? 'Copied' : 'Copy'}
      </Button>
    </div>
  );
};

export default CopyBlock;
