// Тема A4: light/dark через data-theme на <html>, persisted у localStorage.
// Миттєве перемикання без перезавантаження (CSS-токени, див. styles.css).

export type Theme = 'dark' | 'light'

export function currentTheme(): Theme {
  return (localStorage.getItem('sh_theme') as Theme) || 'dark'
}

export function applyTheme(t: Theme): void {
  localStorage.setItem('sh_theme', t)
  document.documentElement.dataset.theme = t
}

// застосувати збережену тему одразу на старті
applyTheme(currentTheme())
