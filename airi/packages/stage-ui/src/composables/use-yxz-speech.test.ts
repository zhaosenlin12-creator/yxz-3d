import { describe, expect, it } from 'vitest'

import { hasSpeakableContent, speakableText } from './use-yxz-speech'

describe('speech text preparation', () => {
  it('strips markdown emphasis and links', () => {
    expect(speakableText('**好嘞**，我帮你做一个[校园徽章](https://example.com)')).toBe('好嘞，我帮你做一个校园徽章')
  })

  it('drops fenced code blocks', () => {
    const text = '先看图：\n```json\n{"a":1}\n```\n然后选一张'
    expect(speakableText(text)).not.toContain('json')
    expect(speakableText(text)).toContain('然后选一张')
  })

  it('collapses whitespace', () => {
    expect(speakableText('第一行\n\n  第二行  ')).toBe('第一行 第二行')
  })

  it('caps very long replies', () => {
    const long = '啊'.repeat(600)
    expect(speakableText(long).length).toBe(240)
  })

  it('refuses to speak emoji-only or empty text', () => {
    expect(hasSpeakableContent('🎉🎉🎉')).toBe(false)
    expect(hasSpeakableContent(' 。。。')).toBe(false)
    expect(hasSpeakableContent('好，开始吧')).toBe(true)
    expect(hasSpeakableContent('OK go')).toBe(true)
  })
})
