targetScope = 'subscription'

@description('Resource group name for this isolated PoC.')
param groupName string

param location string

@description('Entra object ID and login of the operator who will bootstrap the new database.')
param operatorObjectId string
param operatorLogin string
@allowed(['User', 'Application'])
param operatorPrincipalType string = 'User'

@secure()
@minLength(64)
@maxLength(64)
@description('SHA-256 hex digest of a newly generated high-entropy PoC write token, not the raw token.')
param writeTokenDigest string

var tags = {
  workload: 'url-shortener-poc'
  environment: 'demo'
}

resource group 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: groupName
  location: location
  tags: tags
}

module resources './resources.bicep' = {
  name: 'url-shortener-poc'
  scope: group
  params: {
    location: location
    operatorObjectId: operatorObjectId
    operatorLogin: operatorLogin
    operatorPrincipalType: operatorPrincipalType
    writeTokenDigest: writeTokenDigest
    tags: tags
  }
}

output resourceGroupName string = group.name
output appName string = resources.outputs.appName
output appUrl string = resources.outputs.appUrl
output sqlServerName string = resources.outputs.sqlServerName
output sqlHost string = resources.outputs.sqlHost
output databaseName string = resources.outputs.databaseName
output appIdentityClientId string = resources.outputs.appIdentityClientId
output seedJobName string = resources.outputs.seedJobName
output seedIdentityName string = resources.outputs.seedIdentityName
output seedIdentityPrincipalId string = resources.outputs.seedIdentityPrincipalId
