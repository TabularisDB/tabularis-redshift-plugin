// @vitest-environment jsdom
import {afterEach, describe, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen} from '@testing-library/react';
import {useCallback, useState} from 'react';
import Form, {type Context} from './Form';

afterEach(cleanup);

describe('connection form', () => {
  it('switches authentication, keeps secrets in the keychain and restores the selected profile', () => {
    let saved: Record<string, string> = {};
    let secrets: NonNullable<Context['secretFields']> = {};
    const hide = vi.fn();
    function Harness({initial = {}}: {initial?: Record<string, string>}) {
      const [extra, setExtra] = useState(initial);
      const [secretFields, setSecrets] = useState<NonNullable<Context['secretFields']>>({});
      const setExtraField = useCallback((key: string, value: string) => setExtra(previous => ({...previous, [key]: value})), []);
      const setSecretField = useCallback((key: string, value: string) => setSecrets(previous => ({...previous, [key]: {value, dirty: true, hasStoredValue: false}})), []);
      saved = extra;
      secrets = secretFields;
      return <Form context={{driver: 'amazon-redshift', extra, setExtraField, setCredentialFieldsHidden: hide, secretFields, setSecretField}} />;
    }
    const first = render(<Harness />);
    fireEvent.change(screen.getByLabelText('Database password'), {target: {value: 'fixture-secret'}});
    expect(secrets.password.value).toBe('fixture-secret');
    expect(JSON.stringify(saved)).not.toContain('fixture-secret');
    expect(screen.queryByRole('option', {name: 'Secrets Manager'})).toBeNull();
    fireEvent.click(screen.getByRole('radio', {name: 'Data API'}));
    expect(screen.queryByRole('option', {name: 'Database username and password'})).toBeNull();
    expect(screen.queryByLabelText('Endpoint')).toBeNull();
    expect(screen.queryByLabelText('Port')).toBeNull();
    expect(screen.queryByLabelText('Database password')).toBeNull();
    fireEvent.change(screen.getByLabelText('AWS profile name'), {target: {value: 'explicit-test-only'}});
    const advanced = screen.getByText('Advanced');
    expect(advanced.closest('details')?.open).toBe(false);
    fireEvent.click(advanced);
    expect(advanced.closest('details')?.open).toBe(true);
    fireEvent.change(screen.getByLabelText('Schema cache retention (minutes)'), {target: {value: '1440'}});
    expect(screen.queryByLabelText('Workgroup name')).toBeNull();
    const persisted = JSON.parse(JSON.stringify(saved));
    first.unmount();
    render(<Harness initial={persisted} />);
    expect((screen.getByRole('radio', {name: 'Data API'}) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText('Database authentication') as HTMLSelectElement).value).toBe('data_api_iam');
    expect((screen.getByLabelText('AWS profile name') as HTMLInputElement).value).toBe('explicit-test-only');
    expect(screen.getByText('Advanced').closest('details')?.open).toBe(false);
    fireEvent.click(screen.getByText('Advanced'));
    expect((screen.getByLabelText('Schema cache retention (minutes)') as HTMLInputElement).value).toBe('1440');
    expect(hide).toHaveBeenCalledWith(true);
  });

  it('requires keychain support and never falls back to plaintext extra', () => {
    render(<Form context={{driver:'amazon-redshift',extra:{},setExtraField:vi.fn(),setCredentialFieldsHidden:vi.fn()}} />);
    expect(screen.getByRole('alert').textContent).toContain('keychain');
    expect(screen.queryByLabelText('Database password')).toBeNull();
  });

  it('represents a stored password without disclosing it', () => {
    const setSecretField=vi.fn();
    render(<Form context={{driver:'amazon-redshift',extra:{mode:'direct',auth:'database'},setExtraField:vi.fn(),setCredentialFieldsHidden:vi.fn(),setSecretField,secretFields:{password:{value:'',hasStoredValue:true,dirty:false}}}} />);
    expect((screen.getByLabelText('Database password') as HTMLInputElement).placeholder).toContain('Stored in Keychain');
    expect(setSecretField).not.toHaveBeenCalled();
  });

  it('does not re-clear host credentials when guest callbacks change identity', () => {
    const first = vi.fn();
    const second = vi.fn();
    const context: Context = {driver:'amazon-redshift',extra:{mode:'data_api',auth:'iam'},
      credentialFieldsHidden:true,setExtraField:vi.fn(),setSecretField:vi.fn(),setCredentialFieldsHidden:first};
    const view=render(<Form context={context} />);
    view.rerender(<Form context={{...context,setCredentialFieldsHidden:second,setExtraField:vi.fn()}} />);
    expect(first).not.toHaveBeenCalled();
    expect(second).not.toHaveBeenCalled();
  });
});
