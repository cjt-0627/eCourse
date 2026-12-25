const invite = new URLSearchParams(location.hash.slice(1)).get('invite') || ''
const button = document.querySelector('button')
const message = document.querySelector('#message')
if (invite) {
  history.replaceState(null, '', location.pathname)
  document.querySelector('h1').textContent = '註冊管理員 Passkey'
  document.querySelector('#intro').textContent = '請在自己的裝置上建立 Passkey。完成後即可進入管理後台。'
  button.querySelector('span').textContent = '建立 Passkey'
}

async function post(path, data) {
  const response = await fetch('/admin/' + path, {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
  })
  if (response.status === 429) throw Error('操作過於頻繁，請稍後再試。')
  if (!response.ok) throw Error(invite ? '邀請無效或驗證失敗，請確認邀請尚未過期。' : '驗證失敗，請使用已註冊的管理員 Passkey。')
  return response
}

button.addEventListener('click', async () => {
  message.textContent = ''
  button.disabled = true
  try {
    if (!window.PublicKeyCredential?.parseRequestOptionsFromJSON || !PublicKeyCredential.parseCreationOptionsFromJSON) {
      throw Error('請使用支援 Passkey 的新版瀏覽器。')
    }
    const options = await (await post('options', {invite})).json()
    const credential = invite
      ? await navigator.credentials.create({publicKey: PublicKeyCredential.parseCreationOptionsFromJSON(options)})
      : await navigator.credentials.get({publicKey: PublicKeyCredential.parseRequestOptionsFromJSON(options)})
    await post('verify', credential.toJSON())
    location.replace('/admin')
  } catch (error) {
    message.textContent = error.name === 'Error' ? error.message : '尚未完成 Passkey 驗證，請再試一次。'
  } finally {
    button.disabled = false
  }
})
