import React from 'react';
import { createRoot } from 'react-dom/client';
import { tx } from '@transifex/native';
import SignupForm from './components/SignupForm.jsx';

tx.init({ token: import.meta.env.VITE_TRANSIFEX_TOKEN });

createRoot(document.getElementById('root')).render(
  <SignupForm username="Joe" />
);
