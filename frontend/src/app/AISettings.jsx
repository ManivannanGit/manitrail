import { useCallback, useEffect, useState } from 'react';
import { CheckCircle2, Loader2 } from 'lucide-react';
import Select from '@/components/kit/Select';
import { aiErrorMessage, getAISettings, getOllamaModels, saveAISettings, testAI } from '@/services/api';
import { cn } from '@/lib/utils';

// Settings → AI: off, or Ollama on this computer. There is no cloud provider.

const OFF = 'none';
const INPUT =
  'w-full rounded-control border border-line bg-surface px-3 py-2 text-sm text-ink outline-none transition-colors duration-fast placeholder:text-ink-faint focus:border-accent';
const BUTTON =
  'inline-flex items-center gap-1.5 rounded-control border border-line bg-surface px-3.5 py-2 text-[13px] font-semibold text-accent transition-colors duration-fast hover:border-accent hover:bg-accent-soft disabled:opacity-60';

const errorText = (err) => {
  const detail = err.response?.data?.detail;
  return Array.isArray(detail) ? 'Check the values and try again.' : aiErrorMessage(err);
};

function Field({ label, hint, htmlFor, children }) {
  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={htmlFor} className="font-medium text-ink">
        {label}
      </label>
      {children}
      {hint && <p className="text-xs text-ink-faint">{hint}</p>}
    </div>
  );
}

const LIST = 'flex list-disc flex-col gap-1 pl-4 text-xs leading-relaxed text-ink-muted marker:text-ink-faint';

function DataNote() {
  return (
    <ul className={LIST}>
      <li>Ollama runs the AI on your computer. Only an address on this computer works, and Ollama’s cloud models are blocked.</li>
      <li>It runs only when you press an AI button.</li>
      <li>Each AI screen has “Show exactly what gets sent”, so you can see what the model is given.</li>
    </ul>
  );
}

// Installed Ollama models as a dropdown, or a note when Ollama isn't running
function OllamaModel({ value, onChange, baseUrl, fallback }) {
  const [models, setModels] = useState(null);
  const [error, setError] = useState(null);

  useEffect(() => {
    let cancelled = false;
    getOllamaModels(baseUrl)
      .then((list) => {
        if (cancelled) return;
        setModels(list);
        // An empty model would mean the provider default, which may not be installed
        if (list.length) onChange((current) => (current && list.includes(current) ? current : list.includes(fallback) ? fallback : list[0]));
        setError(list.length ? null : 'No models installed yet. Run “ollama pull llama3.1” first.');
      })
      .catch((err) => !cancelled && setError(errorText(err)));
    return () => {
      cancelled = true;
    };
  }, [baseUrl, fallback, onChange]);

  if (models?.length) {
    const current = value || models[0];
    return (
      <Select
        label="Ollama model"
        value={current}
        onChange={onChange}
        options={models.map((m) => ({ value: m, label: m }))}
        className="w-full sm:w-72"
      />
    );
  }
  return <p className="text-[13px] text-ink-muted">{error ?? 'Looking for Ollama…'}</p>;
}

export default function AISettings() {
  const [saved, setSaved] = useState(null);
  const [loadError, setLoadError] = useState(null);
  const [provider, setProvider] = useState(OFF);
  const [model, setModel] = useState('');
  const [baseUrl, setBaseUrl] = useState('');
  const [busy, setBusy] = useState(null); // 'test' | 'save'
  const [result, setResult] = useState(null); // { ok, text }

  const pick = useCallback((settings, id) => {
    const spec = settings.providers.find((p) => p.id === id);
    setProvider(id);
    setModel(spec?.model ?? '');
    setBaseUrl(spec?.base_url ?? '');
    setResult(null);
  }, []);

  useEffect(() => {
    getAISettings()
      .then((settings) => {
        setSaved(settings);
        pick(settings, settings.provider ?? OFF);
      })
      .catch(() => setLoadError('Couldn’t read the AI settings. Is the app still running?'));
  }, [pick]);

  if (loadError)
    return (
      <p role="alert" className="mt-1 text-[13px] text-bad">
        {loadError}
      </p>
    );
  if (!saved) return <p className="mt-1 text-[13px] text-ink-muted">Loading…</p>;

  const spec = saved.providers.find((p) => p.id === provider);
  const settings = () => ({
    provider: spec ? provider : null,
    model: model.trim(),
    base_url: baseUrl.trim(),
  });

  const test = async () => {
    setBusy('test');
    setResult(null);
    try {
      const res = await testAI(settings());
      setResult({ ok: true, text: `It works: ${spec.label} answered using ${res.model}.` });
    } catch (err) {
      setResult({ ok: false, text: errorText(err) });
    } finally {
      setBusy(null);
    }
  };

  const save = async () => {
    setBusy('save');
    setResult(null);
    try {
      const next = await saveAISettings(settings());
      setSaved(next);
      pick(next, next.provider ?? OFF);
      setResult({ ok: true, text: spec ? `Saved. AI now uses ${spec.label}.` : 'Saved. AI is off.' });
    } catch (err) {
      setResult({ ok: false, text: errorText(err) });
    } finally {
      setBusy(null);
    }
  };

  const options = [
    { value: OFF, label: 'Off' },
    ...saved.providers.map((p) => ({ value: p.id, label: p.label })),
  ];

  return (
    <div className="mt-2 flex flex-col gap-4">
      <p>
        Optional. AI writes a summary of each period with ways to save, and suggests categories and clean names for
        payees. It runs on your computer with Ollama, which you install separately.
      </p>

      {/* Desktop: the settings on the left, what the AI sees beside them */}
      <div className="grid gap-x-10 gap-y-5 lg:grid-cols-2">
        <div className="flex min-w-0 flex-col gap-4">
          <Field label="AI" htmlFor="ai-provider">
            <Select label="AI" value={provider} onChange={(id) => pick(saved, id)} options={options} className="w-full sm:w-72" />
          </Field>

          {spec && (
            <Field label="Ollama address" htmlFor="ai-base-url" hint="Leave empty for the usual address on your computer.">
              <input
                id="ai-base-url"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder={spec.default_base_url}
                spellCheck={false}
                className={cn(INPUT, 'font-mono sm:w-96')}
              />
            </Field>
          )}

          {spec && (
            <Field
              label="Model"
              htmlFor="ai-model"
              hint="Models already downloaded to Ollama."
            >
              <OllamaModel value={model} onChange={setModel} baseUrl={baseUrl.trim()} fallback={spec.default_model} />
            </Field>
          )}

          {!spec && <p className="text-[13px]">AI is off: nothing is sent anywhere, and the app works fully without it.</p>}
        </div>
        {spec && <DataNote />}
      </div>

      <div className="flex flex-wrap items-center gap-3 border-t border-line pt-4">
        {spec && (
          <button type="button" onClick={test} disabled={busy !== null} className={BUTTON}>
            {busy === 'test' && <Loader2 className="size-3.5 animate-spin" aria-hidden="true" />}
            Test
          </button>
        )}
        <button
          type="button"
          onClick={save}
          disabled={busy !== null}
          className="rounded-control bg-accent px-4 py-2 text-[13px] font-semibold text-accent-fg transition-colors duration-fast hover:bg-accent-hover disabled:opacity-60"
        >
          {busy === 'save' ? 'Saving…' : 'Save'}
        </button>
        {result && (
          <p role={result.ok ? 'status' : 'alert'} className={cn('flex items-center gap-1.5 text-[13px]', result.ok ? 'text-good' : 'text-bad')}>
            {result.ok && <CheckCircle2 className="size-4 shrink-0" strokeWidth={1.8} aria-hidden="true" />}
            {result.text}
          </p>
        )}
      </div>
    </div>
  );
}
