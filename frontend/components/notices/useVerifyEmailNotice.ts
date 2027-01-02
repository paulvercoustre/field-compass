import { useEffect, useRef, useState } from 'react';
import { useAuth } from '../../contexts/AuthContext';
import { sendVerificationEmail } from '../../services/accountApi';
import type { Notice } from './NoticeLine';

/**
 * Asks, on every page, for the account's address to be confirmed, with a way
 * to have the link sent again. Until it is, inviting people and the AI
 * features are refused, saying why, when tried. Shown only when the server
 * sends email.
 */
export const useVerifyEmailNotice = (): Notice | null => {
  const { user, emailEnabled, refreshUser } = useAuth();
  const [state, setState] = useState<'idle' | 'sending' | 'sent'>('idle');
  const [error, setError] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const refresh = useRef(refreshUser);
  refresh.current = refreshUser;
  const unconfirmed = emailEnabled && user?.email_verified === false;

  // The link is usually opened in another tab: coming back here, check again.
  useEffect(() => {
    if (!unconfirmed) return;
    const onFocus = () => refresh.current().catch(() => undefined);
    window.addEventListener('focus', onFocus);
    return () => window.removeEventListener('focus', onFocus);
  }, [unconfirmed]);

  if (!unconfirmed || dismissed) return null;

  const resend = async () => {
    setState('sending');
    setError(null);
    try {
      await sendVerificationEmail();
      setState('sent');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not send the link');
      setState('idle');
    }
  };

  return {
    id: 'verify-email',
    tone: 'warning',
    text:
      state === 'sent'
        ? `We sent a new link to ${user.email}. Open it to confirm your email address.`
        : `Confirm your email address: we sent a link to ${user.email}.`,
    short: state === 'sent' ? 'New link sent' : 'Confirm email',
    error,
    actions:
      state === 'sent'
        ? []
        : [
            {
              label: state === 'sending' ? 'Sending…' : 'Resend',
              onClick: () => void resend(),
              disabled: state === 'sending',
            },
          ],
    // For this visit: until the address is confirmed, some features are refused.
    onDismiss: () => setDismissed(true),
  };
};
