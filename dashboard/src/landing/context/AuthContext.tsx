import { createContext, useContext, useState, useEffect, type ReactNode } from 'react'
import { api } from '../../beta/api'

export interface UserProfile {
  id: string
  name: string
  email: string
  avatar?: string
  tier: 'Free Trial' | 'Creator Pro' | 'Agency Studio' | 'Beta'
  creditsRemaining: number
  totalCredits: number
  engineConnected: boolean
  apiKey?: string
  role?: string
}

export type AuthTab = 'signin' | 'signup' | 'forgot'

interface AuthContextType {
  user: UserProfile | null
  isAuthenticated: boolean
  isLoading: boolean
  isAuthModalOpen: boolean
  authTab: AuthTab
  config?: any
  openAuthModal: (tab?: AuthTab) => void
  closeAuthModal: () => void
  setAuthTab: (tab: AuthTab) => void
  login: (email: string, pass: string) => Promise<{ success: boolean; error?: string }>
  signup: (name: string, email: string, pass: string, code?: string) => Promise<{ success: boolean; error?: string; verificationRequired?: boolean }>
  loginWithOAuth: (provider: 'google' | 'github') => Promise<{ success: boolean; error?: string }>
  logout: () => Promise<void>
  onOpenStudio?: () => void
}

const AuthContext = createContext<AuthContextType | undefined>(undefined)

export function AuthProvider({
  children,
  initialUser = null,
  config = null,
  onSignedIn = null,
  onOpenStudio = null,
}: {
  children: ReactNode
  initialUser?: any
  config?: any
  onSignedIn?: (() => void | Promise<void>) | null
  onOpenStudio?: (() => void) | null
}) {
  const [user, setUser] = useState<UserProfile | null>(() => {
    if (initialUser) {
      return {
        id: initialUser.id,
        name: initialUser.name || initialUser.email?.split('@')[0] || 'Creator',
        email: initialUser.email,
        tier: 'Creator Pro',
        creditsRemaining: initialUser.credits ?? 50,
        totalCredits: 50,
        engineConnected: true,
        role: initialUser.role,
      }
    }
    return null
  })

  useEffect(() => {
    if (initialUser) {
      setUser({
        id: initialUser.id,
        name: initialUser.name || initialUser.email?.split('@')[0] || 'Creator',
        email: initialUser.email,
        tier: 'Creator Pro',
        creditsRemaining: initialUser.credits ?? 50,
        totalCredits: 50,
        engineConnected: true,
        role: initialUser.role,
      })
    } else {
      setUser(null)
    }
  }, [initialUser])

  const [isLoading, setIsLoading] = useState<boolean>(false)
  const [isAuthModalOpen, setIsAuthModalOpen] = useState<boolean>(false)
  const [authTab, setAuthTab] = useState<AuthTab>('signin')

  const openAuthModal = (tab: AuthTab = 'signin') => {
    setAuthTab(tab)
    setIsAuthModalOpen(true)
  }

  const closeAuthModal = () => {
    setIsAuthModalOpen(false)
  }

  const login = async (email: string, pass: string): Promise<{ success: boolean; error?: string }> => {
    setIsLoading(true)
    try {
      await api.login(email, pass)
      if (onSignedIn) {
        await onSignedIn()
      } else {
        const me = await api.me()
        if (me?.user) {
          setUser({
            id: me.user.id,
            name: me.user.name || me.user.email?.split('@')[0] || 'Creator',
            email: me.user.email,
            tier: 'Creator Pro',
            creditsRemaining: me.user.credits ?? 50,
            totalCredits: 50,
            engineConnected: true,
            role: me.user.role,
          })
        }
      }
      setIsAuthModalOpen(false)
      return { success: true }
    } catch (err: any) {
      return { success: false, error: err?.message || 'Invalid email or password' }
    } finally {
      setIsLoading(false)
    }
  }

  const signup = async (name: string, email: string, pass: string, code = ''): Promise<{ success: boolean; error?: string; verificationRequired?: boolean }> => {
    setIsLoading(true)
    try {
      const out = await api.register(email, pass, code)
      if (out?.verificationRequired) {
        return { success: true, verificationRequired: true }
      }
      await api.login(email, pass)
      if (onSignedIn) {
        await onSignedIn()
      } else {
        const me = await api.me()
        if (me?.user) {
          setUser({
            id: me.user.id,
            name: name || me.user.email?.split('@')[0] || 'Creator',
            email: me.user.email,
            tier: 'Free Trial',
            creditsRemaining: me.user.credits ?? 3,
            totalCredits: 3,
            engineConnected: true,
            role: me.user.role,
          })
        }
      }
      setIsAuthModalOpen(false)
      return { success: true }
    } catch (err: any) {
      return { success: false, error: err?.message || 'Failed to create account' }
    } finally {
      setIsLoading(false)
    }
  }

  const loginWithOAuth = async (provider: 'google' | 'github'): Promise<{ success: boolean; error?: string }> => {
    if (provider === 'google') {
      window.location.href = '/api/auth/google/start'
      return { success: true }
    }
    return { success: false, error: 'Provider not supported' }
  }

  const logout = async () => {
    try {
      await api.logout()
    } catch {
      // ignore
    }
    setUser(null)
    if (onSignedIn) {
      await onSignedIn()
    }
  }

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated: !!user,
        isLoading,
        isAuthModalOpen,
        authTab,
        config,
        openAuthModal,
        closeAuthModal,
        setAuthTab,
        login,
        signup,
        loginWithOAuth,
        logout,
        onOpenStudio: onOpenStudio || undefined,
      }}
    >
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth(): AuthContextType {
  const context = useContext(AuthContext)
  if (!context) {
    throw new Error('useAuth must be used within an AuthProvider')
  }
  return context
}
