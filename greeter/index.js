const http = require('node:http')

const PORT = process.env.PORT || 8080
const GREETER_VERSION = process.env.GREETER_VERSION || '1'

const server = http.createServer((req, res) => {
  res.setHeader('Content-Type', 'text/plain; charset=utf-8')

  if (req.url.split('?')[0] !== '/') {
    res.statusCode = 404
    res.end('Not Found\n')
    return
  }

  if (req.method !== 'GET') {
    res.statusCode = 405
    res.setHeader('Allow', 'GET')
    res.end('Method Not Allowed\n')
    return
  }

  res.end(`Hello from version ${GREETER_VERSION}\n`)
})

server.listen(PORT, () => {
  console.log(`Greeter listening on port ${PORT}`)
})
