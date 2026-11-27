import React from 'react';
import { T, useT } from '@transifex/react';

export default function SignupForm({ username }) {
  const t = useT();
  return (
    <form>
      <h1><T _str="Create your account" /></h1>
      <p><T _str="Welcome, {username}" username={username} /></p>
      <input type="email" placeholder={t('Email address')} />
      <button type="submit" title={t('Send the form')}>{t('Sign up')}</button>
    </form>
  );
}
