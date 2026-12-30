import { createContext } from 'react'

export const defaultSite = {name:'Assistant'}
export const Site = createContext<typeof defaultSite | undefined>(undefined)
