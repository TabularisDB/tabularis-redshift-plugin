import {useEffect, useId, useState} from 'react';
import {formStyles} from './formStyles';

type SelectOption = [value: string, label: string];
type ConnectionMode = 'direct' | 'data_api';

const directAuth: SelectOption[] = [
  ['database', 'Database username and password'],
  ['direct_iam', 'IAM temporary database credentials'],
];
const dataAPIAuth: SelectOption[] = [
  ['data_api_iam', 'IAM-derived database identity'],
  ['secret', 'Secrets Manager'],
];

export interface Context {
  driver: string;
  extra: Record<string, string>;
  setExtraField: (key: string, value: string) => void;
  credentialFieldsHidden?: boolean;
  setCredentialFieldsHidden: (hidden: boolean) => void;
  secretFields?: Record<string, {value: string; hasStoredValue: boolean; dirty: boolean}>;
  setSecretField?: (key: string, value: string) => void;
}

export default function Form({context: c}: {context: Context}) {
  const formId = useId();
  const [visibleSecrets, setVisibleSecrets] = useState<Record<string, boolean>>({});
  const e = c.extra;
  const target = e.target || 'provisioned';
  const isDataAPI = e.mode
    ? e.mode === 'data_api'
    : ['data_api_iam', 'db_user', 'secret'].includes(e.auth);
  const mode = isDataAPI ? 'data_api' : 'direct';
  const authOptions: SelectOption[] = isDataAPI
    ? [...dataAPIAuth, ...(target === 'provisioned' ? [['db_user', 'Temporary credentials for DB user'] as SelectOption] : [])]
    : directAuth;
  const savedAuth = e.auth === 'iam' ? (isDataAPI ? 'data_api_iam' : 'direct_iam') : e.auth;
  const auth = authOptions.find(([value]) => value === savedAuth)?.[0] ?? authOptions[0][0];
  const identity = e.aws_identity || 'profile';
  const needsAWS = auth === 'direct_iam' || isDataAPI;
  useEffect(() => {
    // Guest callback identities change when the host sends a new context.
    // Re-clearing credentials continuously would invalidate Save/Test snapshots.
    if (!c.credentialFieldsHidden) c.setCredentialFieldsHidden(true);
  }, [c.credentialFieldsHidden, c.setCredentialFieldsHidden]);

  function field(key: string, label: string, fallback = '', secret = false, type = 'text', placeholder = '') {
    const stored = c.secretFields?.[key];
    const id = `${formId}-${key}`;
    return <div className="rs-field" key={key}>
      <label className="rs-label" htmlFor={id}>{label}</label>
      <div className={secret ? 'rs-secret' : undefined}>
        <input id={id} type={secret && !visibleSecrets[key] ? 'password' : type}
          value={secret ? (stored?.value || '') : (e[key] ?? fallback)}
          placeholder={secret && stored?.hasStoredValue ? 'Stored in Keychain' : placeholder}
          autoComplete="off" autoCorrect="off" autoCapitalize="off" spellCheck={false}
          onChange={event => secret ? c.setSecretField?.(key, event.target.value) : c.setExtraField(key, event.target.value)} />
        {secret && <button className="rs-secret-toggle" type="button"
          aria-label={`${visibleSecrets[key] ? 'Hide' : 'Show'} ${label.toLowerCase()}`}
          aria-pressed={!!visibleSecrets[key]}
          onClick={() => setVisibleSecrets(previous => ({...previous, [key]: !previous[key]}))}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
            <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
            <circle cx="12" cy="12" r="3" />
            {visibleSecrets[key] && <path d="m3 3 18 18" />}
          </svg>
        </button>}
      </div>
    </div>;
  }
  function changeMode(value: ConnectionMode) {
    c.setExtraField('mode', value);
    c.setExtraField('auth', value === 'direct' ? 'database' : 'data_api_iam');
    setVisibleSecrets({});
  }

  function select(key: string, label: string, selected: string, choices: SelectOption[]) {
    const id = `${formId}-${key}`;
    const option = ([value, name]: SelectOption) => <option key={value} value={value}>{name}</option>;
    return <div className="rs-field">
      <label className="rs-label" htmlFor={id}>{label}</label>
      <div className="rs-select">
        <select id={id} aria-label={label} value={selected}
          onChange={event => {
            const value = event.target.value;
            c.setExtraField(key, value);
            if (key === 'auth') setVisibleSecrets({});
            if (key === 'target' && value === 'serverless' && auth === 'db_user') {
              c.setExtraField('auth', 'data_api_iam');
            }
          }}>
          {choices.map(option)}
        </select>
      </div>
    </div>;
  }
  if (!c.setSecretField) return <p role="alert">Tabularis 0.36.0 with plugin keychain fields is required. Do not enter credentials on this host.</p>;
  return <section aria-label="Amazon Redshift connection" className="rs-connection">
    <style>{formStyles}</style>
    <fieldset className="rs-group">
      <legend>Connection mode</legend>
      <div className="rs-mode-switch">
        {([['direct', 'Direct SQL'], ['data_api', 'Data API']] as const).map(([value, name]) => (
          <label className="rs-mode" key={value}>
            <input type="radio" name={`${formId}-mode`} value={value}
              checked={mode === value} onChange={() => changeMode(value)} />
            {name}
          </label>
        ))}
      </div>
    </fieldset>
    <fieldset className="rs-group">
      <legend>Database access</legend>
      <div className={auth === 'database' || auth === 'direct_iam' ? 'rs-row' : 'rs-field'}>
        {select('auth', 'Database authentication', auth, authOptions)}
        {(auth === 'database' || auth === 'direct_iam') && select('tls', 'TLS verification', e.tls || 'verify-full', [['verify-full', 'Certificate and hostname'], ['verify-ca', 'Certificate only']])}
      </div>
      {auth === 'database' ? <div className="rs-row">
        {field('username', 'Database username')}
        {field('password', 'Database password', '', true)}
      </div> : (auth === 'db_user' || (auth === 'direct_iam' && target === 'provisioned')) && field('username', 'Database username')}
      {auth === 'secret' && field('secret_arn', 'Secret ARN', '', false, 'text', 'arn:aws:secretsmanager:…')}
    </fieldset>
    {needsAWS && <fieldset className="rs-group">
      <legend>AWS destination</legend>
      <div className="rs-row">
        {field('region', 'AWS region', '', false, 'text', 'eu-west-1')}
        {select('target', 'Target', target, [['provisioned', 'Provisioned cluster'], ['serverless', 'Serverless workgroup']])}
      </div>
      {target === 'provisioned' ? field('cluster', 'Cluster identifier') : <div className={isDataAPI ? 'rs-field' : 'rs-row'}>
        {field('workgroup', 'Workgroup name')}
        {!isDataAPI && field('account_id', 'AWS account ID')}
      </div>}
    </fieldset>}
    {needsAWS && <fieldset className="rs-group">
      <legend>AWS credentials</legend>
      <div className="rs-row">
        {select('aws_identity', 'AWS signing identity', identity, [['profile', 'Named AWS profile'], ['temporary', 'Temporary AWS credentials']])}
        {identity === 'profile' && field('profile', 'AWS profile name', '', false, 'text', 'Your named profile')}
      </div>
      {identity === 'temporary' && <>
        <div className="rs-row">
          {field('access_key_id', 'AWS access key ID', '', true)}
          {field('secret_access_key', 'AWS secret access key', '', true)}
        </div>
        {field('session_token', 'AWS session token', '', true)}
      </>}
    </fieldset>}
    <details className="rs-advanced">
      <summary>Advanced</summary>
      <div className="rs-advanced-content">
        {field('schema_cache_minutes', 'Schema cache retention (minutes)', '', false, 'number', 'Plugin default')}
        <p className="rs-hint">Leave empty to inherit the plugin setting. Enter 0 to disable caching for this connection.</p>
        <div className="rs-row rs-limits">
          {field('timeout', 'Query deadline (seconds)', '60', false, 'number')}
          {field('max_rows', 'Maximum retained rows', '10000', false, 'number')}
          {field('max_bytes', 'Maximum retained result bytes', '8388608', false, 'number')}
        </div>
      </div>
    </details>
  </section>;
}
