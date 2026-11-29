import { mount } from 'svelte';
import App from './App.svelte';
// The fonts ship with the app: the bench PC may have no internet (docs/design.md)
import '@fontsource-variable/inter';
import '@fontsource-variable/space-grotesk';
import '@fontsource-variable/jetbrains-mono';
import './app.css';
import { theme } from './lib/theme.svelte';

theme.apply(); // before mounting, so charts read the right colours

mount(App, { target: document.getElementById('app')! });
