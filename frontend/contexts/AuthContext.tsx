import React, { createContext, useContext, useState, useEffect, useRef, ReactNode } from 'react';

import { API_BASE_URL, apiFetch, setReauthHandler, TOKEN_KEY } from '../services/apiBase';
import { getAuthOptions } from '../services/accountApi';
import SessionExpiredDialog from '../components/SessionExpiredDialog';
import { forgetSurveyId } from '../utils/selectedSurveyStorage';
import { clearCheckNames } from '../utils/issueNames';
import { readSignupSource } from '../utils/signupSource';
import type { SignInProvider } from '../services/signInApi';

// User type
interface User {
  user_id: string;
  email: string;
  username: string;
  full_name: string | null;
  has_kobo_api_key: boolean;
  kobo_api_url: string;
  is_active: boolean;
  is_admin: boolean;
  /** Listed in USAGE_ADMIN_EMAILS on the server: sees Account Settings › App usage. */
  can_view_usage?: boolean;
  /** The account showed it reads mail at its address; until then shares to it arrive as invitations. */
  email_verified?: boolean;
  /** False for an account that signs in only with Google or Microsoft. */
  has_password?: boolean;
  /** The providers it signs in with. */
  sign_in_methods?: SignInProvider[];
  created_at: string;
  last_login_at: string | null;
  /** How the app behaves for this user; the server fills in defaults. */
  preferences?: UserPreferences;
}

export interface UserPreferences {
  /** After a decision on the Submissions page, open the next submission. */
  auto_advance: boolean;
  /** A/N/H to decide, J/K to move, Z to undo, / to search. */
  review_shortcuts: boolean;
}

type UserUpdates = {
  username?: string;
  full_name?: string;
  kobo_api_url?: string;
  preferences?: Partial<UserPreferences>;
};

/** The Kobo account an API key belongs to, when Kobo says. */
export interface KoboUser {
  username: string;
  email: string;
  organization?: string;
}

// Auth context type
interface AuthContextType {
  user: User | null;
  token: string | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  /** The server can send email: password resets, address confirmation and invitations work. */
  emailEnabled: boolean;
  /** The providers the server lets people sign in with (Google, Microsoft). */
  signInProviders: SignInProvider[];
  login: (email: string, password: string) => Promise<void>;
  register: (
    email: string,
    username: string,
    password: string,
    fullName: string | undefined,
    acceptTerms: boolean,
    inviteToken?: string
  ) => Promise<void>;
  logout: () => void;
  updateUser: (updates: UserUpdates) => Promise<void>;
  connectKobo: (apiUrl: string, apiKey: string) => Promise<KoboUser | null>;
  deleteKoboApiKey: () => Promise<void>;
  testKoboApiKey: () => Promise<{ status: string; message: string; kobo_user?: KoboUser | null }>;
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
  deleteAccount: () => Promise<void>;
  refreshUser: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | undefined>(undefined);

/**
 * Pull a human-readable message out of a failed response.
 *
 * Every call here used to do `(await response.json()).detail` directly, which
 * assumes the server always answers with JSON. It does not: an unhandled
 * backend error returns the plain-text body "Internal Server Error", so
 * response.json() threw and the user saw the parser's complaint --
 * `Unexpected token 'I', "Internal S"... is not valid JSON` -- instead of
 * anything describing the failure.
 *
 * Also flattens FastAPI's 422 `detail`, which is an array of error objects
 * rather than a string and would otherwise render as "[object Object]".
 */
const errorDetail = async (response: Response, fallback: string): Promise<string> => {
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    return `${fallback} (server error ${response.status})`;
  }

  const detail = (body as { detail?: unknown } | null)?.detail;

  if (typeof detail === 'string' && detail.trim()) return detail;

  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item as { msg?: unknown })?.msg)
      .filter((msg): msg is string => typeof msg === 'string');
    if (messages.length) return messages.join('; ');
  }

  return fallback;
};

// Local storage keys

const USER_KEY = 'field_compass_user';

/**
 * Keep a new session's token, as signing in does, for the app to load when
 * the page next opens: after Google or Microsoft hand back a sign-in.
 */
export const startSession = (token: string) => {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.removeItem(USER_KEY);
  forgetSurveyId();
};

export const AuthProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<User | null>(() => {
    const saved = localStorage.getItem(USER_KEY);
    return saved ? JSON.parse(saved) : null;
  });
  const [token, setToken] = useState<string | null>(() => localStorage.getItem(TOKEN_KEY));
  const [isLoading, setIsLoading] = useState(true);
  const [emailEnabled, setEmailEnabled] = useState(false);
  const [signInProviders, setSignInProviders] = useState<SignInProvider[]>([]);
  // A request came back 401 while signed in: the sign-in dialog is open, and
  // this settles the requests waiting on it (true: retry them).
  const [reauthPending, setReauthPending] = useState(false);
  const settleReauth = useRef<((signedIn: boolean) => void) | null>(null);
  const userRef = useRef(user);
  userRef.current = user;

  useEffect(() => {
    setReauthHandler(() => {
      if (!userRef.current) return Promise.resolve(false);
      return new Promise<boolean>((resolve) => {
        settleReauth.current = resolve;
        setReauthPending(true);
      });
    });
    return () => setReauthHandler(null);
  }, []);

  /** Ask for a token for the signed-in account; throws with the server's reason. */
  const requestToken = async (email: string, password: string): Promise<string> => {
    const formData = new URLSearchParams();
    formData.append('username', email); // OAuth2 expects 'username' field
    formData.append('password', password);

    const response = await fetch(`${API_BASE_URL}/api/auth/login`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-www-form-urlencoded',
      },
      body: formData,
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Login failed'));
    }

    const data = await response.json();
    return data.access_token;
  };

  // Signing in again from the dialog keeps everything: the page, the survey
  // selected, what was typed. Only the token changes.
  const signInAgain = async (password: string) => {
    if (!user) return;
    const newToken = await requestToken(user.email, password);
    setToken(newToken);
    localStorage.setItem(TOKEN_KEY, newToken);
    setReauthPending(false);
    settleReauth.current?.(true);
    settleReauth.current = null;
  };

  const signOutFromDialog = () => {
    setReauthPending(false);
    settleReauth.current?.(false);
    settleReauth.current = null;
    logout();
  };

  // Helper to make authenticated API requests. A 401 opens the sign-in
  // dialog (see apiFetch); one that remains means the person signed out.
  const authFetch = async (endpoint: string, options: RequestInit = {}) => {
    const headers: Record<string, string> = {
      'Content-Type': 'application/json',
      ...(options.headers as Record<string, string> | undefined),
    };

    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const response = await apiFetch(`${API_BASE_URL}${endpoint}`, {
      ...options,
      headers,
    });

    if (response.status === 401) {
      // Token expired or invalid
      logout();
      throw new Error('Your session has expired. Sign in again.');
    }

    return response;
  };

  // Whether email works, and which providers are set up, decide what the
  // sign-in page and the banner offer.
  useEffect(() => {
    getAuthOptions()
      .then((options) => {
        setEmailEnabled(options.email_enabled);
        setSignInProviders(options.sign_in_providers ?? []);
      })
      .catch(() => setEmailEnabled(false));
  }, []);

  // Verify token and refresh user on mount
  useEffect(() => {
    const verifyToken = async () => {
      if (!token) {
        setIsLoading(false);
        return;
      }

      try {
        // On load, an expired token simply signs out: there is no work on
        // the page to keep, so no dialog.
        const response = await fetch(`${API_BASE_URL}/api/users/me`, {
          headers: { Authorization: `Bearer ${token}` },
        });
        if (response.ok) {
          const userData = await response.json();
          setUser(userData);
          localStorage.setItem(USER_KEY, JSON.stringify(userData));
        } else {
          // Token invalid
          logout();
        }
      } catch (error) {
        console.error('Token verification failed:', error);
        logout();
      } finally {
        setIsLoading(false);
      }
    };

    verifyToken();
  }, []);

  const login = async (email: string, password: string) => {
    const newToken = await requestToken(email, password);

    setToken(newToken);
    localStorage.setItem(TOKEN_KEY, newToken);

    // Signing in starts on the empty state, never on a survey left over from
    // whoever used this tab before -- which may be a different account whose
    // surveys this user cannot even see.
    forgetSurveyId();

    // Fetch user profile
    const userResponse = await fetch(`${API_BASE_URL}/api/users/me`, {
      headers: {
        Authorization: `Bearer ${newToken}`,
      },
    });

    if (userResponse.ok) {
      const userData = await userResponse.json();
      setUser(userData);
      localStorage.setItem(USER_KEY, JSON.stringify(userData));
    }
  };

  const register = async (
    email: string,
    username: string,
    password: string,
    fullName: string | undefined,
    acceptTerms: boolean,
    inviteToken?: string
  ) => {
    const response = await fetch(`${API_BASE_URL}/api/auth/register`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({
        email,
        username,
        password,
        full_name: fullName,
        accept_terms: acceptTerms,
        signup_source: readSignupSource(),
        // From an invitation sent to this address: it confirms the address.
        invite_token: inviteToken,
      }),
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Registration failed'));
    }

    // Auto-login after registration
    await login(email, password);
  };

  const logout = () => {
    setToken(null);
    setUser(null);
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    forgetSurveyId();
    clearCheckNames();
  };

  const updateUser = async (updates: UserUpdates) => {
    const response = await authFetch('/api/users/me', {
      method: 'PUT',
      body: JSON.stringify(updates),
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Update failed'));
    }

    const userData = await response.json();
    setUser(userData);
    localStorage.setItem(USER_KEY, JSON.stringify(userData));
  };

  // Server and key are checked by Kobo and saved together; nothing is saved
  // if Kobo turns the key down.
  const connectKobo = async (apiUrl: string, apiKey: string): Promise<KoboUser | null> => {
    const response = await authFetch('/api/users/me/kobo-connection', {
      method: 'PUT',
      body: JSON.stringify({ kobo_api_url: apiUrl, kobo_api_token: apiKey }),
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Could not connect to Kobo'));
    }

    const { user: userData, kobo_user } = await response.json();
    setUser(userData);
    localStorage.setItem(USER_KEY, JSON.stringify(userData));
    return kobo_user ?? null;
  };

  const deleteKoboApiKey = async () => {
    const response = await authFetch('/api/users/me/kobo-api-key', {
      method: 'DELETE',
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Could not delete the API key'));
    }

    const userData = await response.json();
    setUser(userData);
    localStorage.setItem(USER_KEY, JSON.stringify(userData));
  };

  const testKoboApiKey = async () => {
    const response = await authFetch('/api/users/me/kobo-api-key/test');

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Could not test the API key'));
    }

    return response.json();
  };

  const changePassword = async (currentPassword: string, newPassword: string) => {
    // Passwords go in the JSON body, never the query string -- a URL would be
    // recorded in access logs, proxy logs and browser history.
    const response = await authFetch('/api/users/me/password', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        current_password: currentPassword,
        new_password: newPassword,
      }),
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Could not change the password'));
    }
  };

  const deleteAccount = async () => {
    const response = await authFetch('/api/users/me', {
      method: 'DELETE',
    });

    if (!response.ok) {
      throw new Error(await errorDetail(response, 'Could not delete the account'));
    }

    logout();
  };

  const refreshUser = async () => {
    const response = await authFetch('/api/users/me');
    if (response.ok) {
      const userData = await response.json();
      setUser(userData);
      localStorage.setItem(USER_KEY, JSON.stringify(userData));
    }
  };

  return (
    <AuthContext.Provider
      value={{
        user,
        token,
        isLoading,
        isAuthenticated: !!user && !!token,
        emailEnabled,
        signInProviders,
        login,
        register,
        logout,
        updateUser,
        connectKobo,
        deleteKoboApiKey,
        testKoboApiKey,
        changePassword,
        deleteAccount,
        refreshUser,
      }}
    >
      {children}
      {reauthPending && user && (
        <SessionExpiredDialog
          email={user.email}
          hasPassword={user.has_password !== false}
          providers={signInProviders.filter((p) => user.sign_in_methods?.includes(p))}
          onSignIn={signInAgain}
          onSignOut={signOutFromDialog}
        />
      )}
    </AuthContext.Provider>
  );
};

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
};

/** The review queue's settings for the signed-in user, defaults included. */
export const useReviewPreferences = (): { autoAdvance: boolean; shortcuts: boolean } => {
  const { user } = useAuth();
  return {
    autoAdvance: user?.preferences?.auto_advance ?? true,
    shortcuts: user?.preferences?.review_shortcuts ?? true,
  };
};
