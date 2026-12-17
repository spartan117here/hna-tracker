import React, { useState } from "react";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Eye, EyeOff, Gem, Loader2 } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { extractLoginError } from "../services/apiClient";
import { AlertBanner } from "../components/UI";

const loginSchema = z.object({
  username: z.string().min(2, "Enter your username"),
  password: z.string().min(1, "Enter your password"),
});

type LoginFormValues = z.infer<typeof loginSchema>;

export const LoginPage: React.FC = () => {
  const { login } = useAuth();
  const navigate = useNavigate();
  const [serverError, setServerError] = useState<{ title: string; message: string } | null>(null);
  const [showPassword, setShowPassword] = useState(false);

  const {
    register,
    handleSubmit,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
  });

  const onSubmit = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      await login(values.username, values.password);
      navigate("/");
    } catch (err) {
      setServerError(extractLoginError(err));
    }
  };

  return (
    <div className="min-h-screen flex flex-col lg:flex-row bg-slate-50">
      {/* Mobile-First Navy Brand Header / Desktop Left Panel */}
      <div className="bg-navy-900 text-white px-5 py-7 sm:px-8 lg:w-5/12 lg:p-12 lg:flex lg:flex-col lg:justify-between border-b lg:border-b-0 lg:border-r border-navy-800">
        <div className="flex items-center gap-3 max-w-md mx-auto lg:mx-0">
          <div className="w-11 h-11 rounded-lg bg-navy-800 border border-gold-500/50 flex items-center justify-center text-gold-400 shrink-0">
            <Gem className="w-6 h-6" />
          </div>
          <div>
            <div className="text-base sm:text-lg font-semibold tracking-tight">Pothys Swarna Mahal</div>
            <div className="text-xs text-gold-400 uppercase tracking-widest font-medium">HNA Tracker</div>
          </div>
        </div>

        <div className="hidden lg:block mt-16">
          <h1 className="text-3xl font-semibold tracking-tight leading-snug">
            HNA Event Invitation &amp; Sales Attribution Portal
          </h1>
          <p className="mt-4 text-sm text-slate-300 leading-relaxed max-w-md">
            Manage HNI invitations, follow-ups, two-day showcase attendance, Excel sync, and cross-branch purchase attribution from any mobile or desktop browser.
          </p>
        </div>

        <div className="hidden lg:block text-xs text-slate-400 border-t border-navy-800 pt-5">
          Pothys Swarna Mahal · Internal HNA Operations
        </div>
      </div>

      {/* Centered Login Form */}
      <div className="flex-1 flex items-start sm:items-center justify-center px-4 py-6 sm:p-8">
        <div className="w-full max-w-md bg-white border border-slate-200 rounded-lg shadow-sm p-5 sm:p-8">
          <div className="mb-5">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-gold-600">
              Pothys Swarna Mahal
            </div>
            <h2 className="text-xl font-semibold text-navy-900 mt-1">HNA Tracker Sign In</h2>
            <p className="text-xs text-slate-500 mt-1">Enter your assigned username and password.</p>
          </div>

          {serverError && (
            <div className="mb-4">
              <AlertBanner type="error" title={serverError.title}>
                {serverError.message}
              </AlertBanner>
            </div>
          )}

          <form onSubmit={handleSubmit(onSubmit)} className="space-y-4">
            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1.5" htmlFor="username">
                Username
              </label>
              <input
                id="username"
                type="text"
                autoComplete="username"
                autoCapitalize="characters"
                {...register("username")}
                className="w-full px-3.5 py-2.5 min-h-[44px] text-base sm:text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-navy-900/20 focus:border-navy-900"
                placeholder="Enter username"
              />
              {errors.username && (
                <p className="text-xs text-rose-600 mt-1">{errors.username.message}</p>
              )}
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1.5" htmlFor="password">
                Password
              </label>
              <div className="relative">
                <input
                  id="password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  {...register("password")}
                  className="w-full pl-3.5 pr-12 py-2.5 min-h-[44px] text-base sm:text-sm border border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-navy-900/20 focus:border-navy-900"
                  placeholder="Enter password"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  className="absolute right-1 top-1/2 -translate-y-1/2 w-10 h-10 flex items-center justify-center text-slate-500 hover:text-navy-900 rounded"
                >
                  {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                </button>
              </div>
              {errors.password && (
                <p className="text-xs text-rose-600 mt-1">{errors.password.message}</p>
              )}
            </div>

            <button
              type="submit"
              disabled={isSubmitting}
              className="w-full min-h-[48px] py-3 px-4 bg-navy-900 hover:bg-navy-800 active:bg-navy-950 disabled:opacity-60 text-white text-sm font-semibold rounded-md transition-colors flex items-center justify-center gap-2"
            >
              {isSubmitting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Signing in...
                </>
              ) : (
                "Sign In"
              )}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
};
