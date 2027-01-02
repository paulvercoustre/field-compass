import { useAutomaticChecksNotice } from './useAutomaticChecksNotice';
import { useFormChangeNotice } from './useFormChangeNotice';
import { useSetupNotice } from './useSetupNotice';
import { useTestCopyNotice } from './useTestCopyNotice';
import { useVerifyEmailNotice } from './useVerifyEmailNotice';
import type { Notice } from './NoticeLine';

/**
 * What to know or do about the open survey and the account, for the bell. In
 * order: what can spoil the data, what a test copy was made for, the next
 * step, the account, then what is only good to know.
 */
export const useNotices = (): Notice[] =>
  [
    useFormChangeNotice(),
    useTestCopyNotice(),
    useSetupNotice(),
    useVerifyEmailNotice(),
    useAutomaticChecksNotice(),
  ].filter((notice): notice is Notice => notice !== null);
