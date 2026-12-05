import { describe, it, expect, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import AppShell from './AppShell'
import { ThemeProvider } from '../theme/ThemeContext'
import { PageHeaderProvider } from './PageHeaderContext'
import { BANK_CONFIG } from '../config/bank.config'

vi.mock('react-router-dom', async () => {
  const actual = await vi.importActual('react-router-dom')
  return { ...actual }
})

function renderShell(pathname = '/cts', children = <div>content</div>) {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <ThemeProvider>
        <PageHeaderProvider>
          <AppShell>{children}</AppShell>
        </PageHeaderProvider>
      </ThemeProvider>
    </MemoryRouter>
  )
}

describe('AppShell sidebar navigation', () => {
  it('renders the ASTRA logo', () => {
    renderShell()
    expect(screen.getByText('stra')).toBeTruthy()
  })

  it('renders CTS module section', () => {
    renderShell()
    const ctsBtns = screen.getAllByText('CTS')
    expect(ctsBtns.length).toBeGreaterThan(0)
  })

  it('renders Admin module section', () => {
    renderShell()
    const adminItems = screen.getAllByText('Admin')
    expect(adminItems.length).toBeGreaterThan(0)
  })

  it('shows CTS nav items when CTS module is expanded', () => {
    renderShell('/cts')
    expect(screen.getByText('Human Review Queue')).toBeTruthy()
    expect(screen.getByText('Hold Queue')).toBeTruthy()
    expect(screen.getByText('Settlement')).toBeTruthy()
  })

  it('shows breadcrumb for /cts route', () => {
    renderShell('/cts')
    expect(screen.getByText('Validation IQ — Human Review')).toBeTruthy()
  })

  it('shows breadcrumb for /cts/settlement route', () => {
    renderShell('/cts/settlement')
    expect(screen.getByText('Settlement Lifecycle')).toBeTruthy()
  })

  it('renders collapse button', () => {
    renderShell()
    const collapseBtn = screen.getByTitle('Collapse sidebar')
    expect(collapseBtn).toBeTruthy()
  })

  it('collapses sidebar when collapse button is clicked', () => {
    renderShell()
    const collapseBtn = screen.getByTitle('Collapse sidebar')
    fireEvent.click(collapseBtn)
    expect(screen.queryByTitle('Expand sidebar')).toBeTruthy()
    expect(screen.queryByText('Human Review Queue')).toBeNull()
  })

  it('expands sidebar from collapsed state', () => {
    renderShell()
    fireEvent.click(screen.getByTitle('Collapse sidebar'))
    fireEvent.click(screen.getByTitle('Expand sidebar'))
    expect(screen.getByText('Human Review Queue')).toBeTruthy()
  })

  it('renders theme toggle button', () => {
    renderShell()
    const toggleBtns = screen.getAllByTitle(/Switch to/)
    expect(toggleBtns.length).toBeGreaterThan(0)
  })

  it('renders user avatar with initials', () => {
    renderShell()
    expect(screen.getByText('D')).toBeTruthy()
  })

  it('opens profile menu on avatar click', () => {
    renderShell()
    const avatarBtn = screen.getByText('Demo User').closest('button')
    fireEvent.click(avatarBtn)
    expect(screen.getByText('Sign Out')).toBeTruthy()
  })

  it('renders children content', () => {
    renderShell('/cts', <div>Hello World Content</div>)
    expect(screen.getByText('Hello World Content')).toBeTruthy()
  })

  const openModule = (name) => {
    const button = screen.getAllByText(name).map(el => el.closest('button')).find(Boolean)
    fireEvent.click(button)
  }

  it('shows Admin items after clicking Admin module', () => {
    renderShell('/cts')
    openModule('Admin')
    expect(screen.getByText('Allocation Panel')).toBeTruthy()
  })

  it('has user management as its own module', () => {
    renderShell('/cts')
    openModule('Users')
    for (const item of ['Users and access', 'Sign-in log', 'Activity report', 'Allowed email domains']) {
      expect(screen.getByText(item)).toBeTruthy()
    }
  })

  it('shows bank name in topbar', () => {
    renderShell()
    const bankNames = screen.getAllByText(BANK_CONFIG.bank_short_name)
    expect(bankNames.length).toBeGreaterThan(0)
  })
})
