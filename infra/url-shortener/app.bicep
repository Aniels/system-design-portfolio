param name string
param location string
param tags object
param environmentId string
param identityId string
param identityClientId string
param sqlHost string
param databaseName string

@secure()
param writeTokenDigest string

var source = [
  { name: 'package.json', content: loadTextContent('../../case-studies/01-url-shortener/poc/package.json') }
  { name: 'package-lock.json', content: loadTextContent('../../case-studies/01-url-shortener/poc/package-lock.json') }
  { name: 'http.mjs', content: loadTextContent('../../case-studies/01-url-shortener/poc/http.mjs') }
  { name: 'start.mjs', content: loadTextContent('../../case-studies/01-url-shortener/poc/start.mjs') }
  { name: 'origin.mjs', content: loadTextContent('../../case-studies/01-url-shortener/poc/origin.mjs') }
]
var sourceFiles = [for file in source: { name: replace(file.name, '.', '-'), value: file.content }]

resource app 'Microsoft.App/containerApps@2025-07-01' = {
  name: name
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identityId}': {}
    }
  }
  properties: {
    environmentId: environmentId
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: true, allowInsecure: false, targetPort: 8080, transport: 'auto' }
      secrets: concat([{ name: 'write-token-digest', value: writeTokenDigest }], sourceFiles)
    }
    template: {
      containers: [
        {
          name: 'api'
          image: 'node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8'
          // The PoC mounts its source and uses the lockfile instead of a separate build or registry.
          command: [
            '/bin/sh'
            '-c'
            'set -eu; mkdir -p /tmp/url-poc; cd /tmp/url-poc; for f in package.json package-lock.json http.mjs start.mjs origin.mjs; do cp "/poc-source/$f" "$f"; done; npm ci --omit=dev --no-audit --no-fund; exec node start.mjs'
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          volumeMounts: [{ volumeName: 'poc-source', mountPath: '/poc-source' }]
          env: [
            { name: 'SQL_HOST', value: sqlHost }
            { name: 'SQL_DATABASE', value: databaseName }
            { name: 'AZURE_CLIENT_ID', value: identityClientId }
            { name: 'WRITE_TOKEN_DIGEST', secretRef: 'write-token-digest' }
          ]
          probes: [
            {
              type: 'Startup'
              httpGet: { path: '/healthz', port: 8080 }
              periodSeconds: 5
              failureThreshold: 36
            }
          ]
        }
      ]
      scale: { minReplicas: 0, maxReplicas: 1 }
      volumes: [
        {
          name: 'poc-source'
          storageType: 'Secret'
          secrets: [for file in source: { secretRef: replace(file.name, '.', '-'), path: file.name }]
        }
      ]
    }
  }
}

output appName string = app.name
output appUrl string = 'https://${app.properties.configuration.ingress.fqdn}'
