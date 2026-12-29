import { cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DPA_URL, TERMS_URL } from '../constants/links';
import LoginPage from './LoginPage';

const auth = vi.hoisted(() => ({
  login: vi.fn(),
  register: vi.fn(),
  emailEnabled: true,
  signInProviders: [] as string[],
}));
vi.mock('../contexts/AuthContext', () => ({
  useAuth: () => ({
    login: auth.login,
    register: auth.register,
    emailEnabled: auth.emailEnabled,
    signInProviders: auth.signInProviders,
    isLoading: false,
  }),
}));
const account = vi.hoisted(() => ({ requestPasswordReset: vi.fn() }));
vi.mock('../services/accountApi', () => account);

// The marketing site's "Create an account" buttons open the form this way.
function openSignUp() {
  window.location.hash = '#register';
  const page = render(<LoginPage />);
  const field = (id: string, value: string) =>
    fireEvent.change(page.container.querySelector(`#${id}`) as HTMLInputElement, { target: { value } });
  field('email', 'alice@example.org');
  field('password', 'Str0ngPassw0rd!23');
  return page;
}

describe('Sign-up', () => {
  beforeEach(() => {
    auth.register.mockReset().mockResolvedValue(undefined);
  });

  afterEach(() => {
    cleanup();
    window.location.hash = '';
  });

  it('links the terms of service and the data processing agreement', () => {
    const page = openSignUp();

    expect(page.getByRole('link', { name: 'terms of service' }).getAttribute('href')).toBe(TERMS_URL);
    expect(page.getByRole('link', { name: 'data processing agreement' }).getAttribute('href')).toBe(DPA_URL);
  });

  it('does not create an account until the terms are accepted', async () => {
    const page = openSignUp();

    fireEvent.submit(page.getByRole('button', { name: 'Create account' }));

    expect(await page.findByText(/Accept the terms of service/)).toBeTruthy();
    expect(auth.register).not.toHaveBeenCalled();
  });

  it('asks for an email and a password only, and can show the password', () => {
    const page = openSignUp();
    const password = page.container.querySelector('#password') as HTMLInputElement;

    expect(page.container.querySelectorAll('input')).toHaveLength(3); // and the terms
    expect(password.type).toBe('password');
    fireEvent.click(page.getByRole('button', { name: 'Show password' }));
    expect(password.type).toBe('text');
  });

  it('sends the acceptance with the account', async () => {
    const page = openSignUp();

    fireEvent.click(page.getByRole('checkbox'));
    fireEvent.submit(page.getByRole('button', { name: 'Create account' }));

    await waitFor(() =>
      expect(auth.register).toHaveBeenCalledWith('alice@example.org', 'Str0ngPassw0rd!23', true, undefined)
    );
  });
});

describe('Forgotten password', () => {
  beforeEach(() => {
    auth.emailEnabled = true;
    account.requestPasswordReset.mockReset().mockResolvedValue({
      message: "If an account uses this address, we've sent it a reset link.",
    });
  });

  afterEach(cleanup);

  it('emails a link to the address given', async () => {
    const page = render(<LoginPage />);

    fireEvent.click(page.getByRole('button', { name: 'Forgot password?' }));
    expect(page.getByRole('heading', { name: 'Reset your password' })).toBeTruthy();
    expect(page.container.querySelector('#password')).toBeNull();
    fireEvent.change(page.container.querySelector('#email') as HTMLInputElement, {
      target: { value: 'alice@example.org' },
    });
    fireEvent.submit(page.getByRole('button', { name: 'Email me a link' }));

    expect(await page.findByText(/we've sent it a reset link/)).toBeTruthy();
    expect(account.requestPasswordReset).toHaveBeenCalledWith('alice@example.org');
    expect(page.queryByRole('button', { name: 'Email me a link' })).toBeNull();
  });

  it('opens on it from the "password changed" email', () => {
    window.location.hash = '#forgot';
    const page = render(<LoginPage />);
    window.location.hash = '';

    expect(page.getByRole('heading', { name: 'Reset your password' })).toBeTruthy();
    expect(page.getByRole('button', { name: 'Email me a link' })).toBeTruthy();
  });

  it('is not offered when the server cannot send email', () => {
    auth.emailEnabled = false;
    const page = render(<LoginPage />);

    expect(page.queryByRole('button', { name: 'Forgot password?' })).toBeNull();
  });
});

describe('From an invitation', () => {
  const offer = {
    email: 'carol@example.org',
    survey_name: 'Household survey',
    invited_by: 'Alice',
    permission_level: 'viewer' as const,
    status: 'open' as const,
    account_exists: false,
  };

  beforeEach(() => {
    auth.register.mockReset().mockResolvedValue(undefined);
  });

  afterEach(cleanup);

  it('creates the account for the invited address, with the invitation', async () => {
    const page = render(<LoginPage invitation={{ token: 'tok', offer }} />);

    expect(page.getByText(/Alice invited you to/)).toBeTruthy();
    const email = page.container.querySelector('#email') as HTMLInputElement;
    expect(email.value).toBe('carol@example.org');
    expect(email.readOnly).toBe(true);
    const field = (id: string, value: string) =>
      fireEvent.change(page.container.querySelector(`#${id}`) as HTMLInputElement, { target: { value } });
    field('password', 'Str0ngPassw0rd!23');
    fireEvent.click(page.getByRole('checkbox'));
    fireEvent.submit(page.getByRole('button', { name: 'Create account' }));

    await waitFor(() =>
      expect(auth.register).toHaveBeenCalledWith('carol@example.org', 'Str0ngPassw0rd!23', true, 'tok')
    );
  });

  it('opens on signing in when the address has an account', () => {
    const page = render(<LoginPage invitation={{ token: 'tok', offer: { ...offer, account_exists: true } }} />);

    expect(page.getByRole('heading', { name: 'Sign in to Field Compass' })).toBeTruthy();
  });
});

describe('Google and Microsoft', () => {
  afterEach(() => {
    cleanup();
    auth.signInProviders = [];
    window.history.replaceState(null, '', '/');
  });

  it('offers the providers the server has set up', () => {
    auth.signInProviders = ['google', 'microsoft'];
    const page = render(<LoginPage />);

    const google = page.getByRole('link', { name: 'Continue with Google' });
    expect(google.getAttribute('href')).toMatch(/\/api\/auth\/oauth\/google\/start\?next=%2F$/);
    expect(page.getByRole('link', { name: 'Continue with Microsoft' })).toBeTruthy();
  });

  it('offers none when none is set up', () => {
    const page = render(<LoginPage />);

    expect(page.queryByRole('link', { name: /Continue with/ })).toBeNull();
  });

  it('from an invitation, comes back to it', () => {
    auth.signInProviders = ['microsoft'];
    const offer = {
      email: 'carol@example.org',
      survey_name: 'Household survey',
      invited_by: 'Alice',
      permission_level: 'viewer' as const,
      status: 'open' as const,
      account_exists: false,
    };
    const page = render(<LoginPage invitation={{ token: 'tok', offer }} />);

    expect(page.getByRole('link', { name: 'Continue with Microsoft' }).getAttribute('href')).toContain(
      `next=${encodeURIComponent('/invite?token=tok')}`
    );
  });

  it('says why a sign-in came back without signing in', () => {
    window.history.replaceState(null, '', '/?sign_in_error=account_exists');
    const page = render(<LoginPage />);

    expect(page.getByText(/An account already uses this email address/)).toBeTruthy();
    expect(window.location.search).toBe('');
  });
});
