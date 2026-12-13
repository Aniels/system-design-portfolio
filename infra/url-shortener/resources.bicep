param location string
param tags object
param operatorObjectId string
param operatorLogin string
@allowed(['User', 'Application'])
param operatorPrincipalType string

@secure()
param writeTokenDigest string

var suffix = uniqueString(subscription().id, resourceGroup().id, location, 'url-shortener-poc')

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'azmi${suffix}'
  location: location
  tags: tags
}

resource sql 'Microsoft.Sql/servers@2023-08-01' = {
  name: 'azsql${suffix}'
  location: location
  tags: tags
  properties: {
    administrators: {
      administratorType: 'ActiveDirectory'
      principalType: operatorPrincipalType
      login: operatorLogin
      sid: operatorObjectId
      tenantId: subscription().tenantId
      azureADOnlyAuthentication: true
    }
    minimalTlsVersion: '1.2'
    publicNetworkAccess: 'Disabled'
  }
}

resource database 'Microsoft.Sql/servers/databases@2024-05-01-preview' = {
  parent: sql
  name: 'shortener'
  location: location
  tags: tags
  sku: {
    name: 'GP_S_Gen5'
    tier: 'GeneralPurpose'
    family: 'Gen5'
    capacity: 2
  }
  properties: {
    maxSizeBytes: 34359738368
    requestedBackupStorageRedundancy: 'Local'
    useFreeLimit: true
    freeLimitExhaustionBehavior: 'AutoPause'
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'azvnet${suffix}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.46.0.0/24'] }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: '10.46.0.0/27'
          delegations: [{ name: 'container-apps', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      { name: 'sql', properties: { addressPrefix: '10.46.0.32/28', privateEndpointNetworkPolicies: 'Disabled' } }
    ]
  }
}

resource appSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: vnet
  name: 'apps'
}

resource sqlSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: vnet
  name: 'sql'
}

resource endpoint 'Microsoft.Network/privateEndpoints@2024-05-01' = {
  name: 'azpe${suffix}'
  location: location
  tags: tags
  properties: {
    subnet: { id: sqlSubnet.id }
    privateLinkServiceConnections: [
      { name: 'sql', properties: { privateLinkServiceId: sql.id, groupIds: ['sqlServer'] } }
    ]
  }
}

#disable-next-line no-hardcoded-env-urls // This is the Azure SQL Private Link DNS zone for Azure public cloud.
resource dns 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'privatelink.database.windows.net'
  location: 'global'
  tags: tags
}

resource dnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: dns
  name: 'poc'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}

resource dnsGroup 'Microsoft.Network/privateEndpoints/privateDnsZoneGroups@2024-05-01' = {
  parent: endpoint
  name: 'default'
  properties: {
    privateDnsZoneConfigs: [
      { name: 'sql', properties: { privateDnsZoneId: dns.id } }
    ]
  }
}

resource seedIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'azseed${suffix}'
  location: location
  tags: tags
}

resource env 'Microsoft.App/managedEnvironments@2025-07-01' = {
  name: 'azenv${suffix}v2'
  location: location
  tags: tags
  properties: {
    vnetConfiguration: { infrastructureSubnetId: appSubnet.id, internal: false }
    workloadProfiles: [
      { name: 'Consumption', workloadProfileType: 'Consumption' }
    ]
  }
}

var nodeImage = 'node:24-bookworm-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8'

module web './app.bicep' = {
  name: 'url-shortener-api'
  params: {
    name: 'azapp${suffix}v2'
    location: location
    tags: tags
    environmentId: env.id
    identityId: identity.id
    identityClientId: identity.properties.clientId
    sqlHost: sql.properties.fullyQualifiedDomainName
    databaseName: database.name
    writeTokenDigest: writeTokenDigest
  }
  dependsOn: [dnsGroup, dnsLink]
}

var seedFiles = [
  { name: 'package-json', value: loadTextContent('../../case-studies/01-url-shortener/poc/package.json') }
  { name: 'package-lock-json', value: loadTextContent('../../case-studies/01-url-shortener/poc/package-lock.json') }
  { name: 'bootstrap-mjs', value: loadTextContent('./bootstrap.mjs') }
  { name: 'schema-sql', value: loadTextContent('./schema.sql') }
]

resource seed 'Microsoft.App/jobs@2025-07-01' = {
  name: 'azjob${suffix}'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${seedIdentity.id}': {}
    }
  }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      triggerType: 'Manual'
      replicaRetryLimit: 0
      replicaTimeout: 360
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
      secrets: seedFiles
    }
    template: {
      containers: [
        {
          name: 'seed'
          image: nodeImage
          command: [
            '/bin/sh'
            '-c'
            'set -eu; mkdir -p /tmp/url-seed; cd /tmp/url-seed; for f in package.json package-lock.json bootstrap.mjs schema.sql; do cp "/seed-source/$f" "$f"; done; npm ci --omit=dev --no-audit --no-fund; exec node bootstrap.mjs'
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          volumeMounts: [{ volumeName: 'seed-source', mountPath: '/seed-source' }]
          env: [
            { name: 'SQL_HOST', value: sql.properties.fullyQualifiedDomainName }
            { name: 'SQL_DATABASE', value: database.name }
            { name: 'SQL_APP_CLIENT_ID', value: identity.properties.clientId }
            { name: 'SQL_BOOTSTRAP_CLIENT_ID', value: seedIdentity.properties.clientId }
          ]
        }
      ]
      volumes: [
        {
          name: 'seed-source'
          storageType: 'Secret'
          secrets: [
            { secretRef: 'package-json', path: 'package.json' }
            { secretRef: 'package-lock-json', path: 'package-lock.json' }
            { secretRef: 'bootstrap-mjs', path: 'bootstrap.mjs' }
            { secretRef: 'schema-sql', path: 'schema.sql' }
          ]
        }
      ]
    }
  }
  dependsOn: [dnsGroup, dnsLink]
}

output appName string = web.outputs.appName
output appUrl string = web.outputs.appUrl
output sqlServerName string = sql.name
output sqlHost string = sql.properties.fullyQualifiedDomainName
output databaseName string = database.name
output appIdentityClientId string = identity.properties.clientId
output seedJobName string = seed.name
output seedIdentityName string = seedIdentity.name
output seedIdentityPrincipalId string = seedIdentity.properties.principalId
