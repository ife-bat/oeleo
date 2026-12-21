// A simulated oeleo lab in Azure: an instrument PC, a user PC and a RHEL
// server on one private network. Deploy with deploy.ps1 (see README.md).
//
//   lab PC   Windows 11, oeleo + fake instrument, copies to the server over SSH.
//            Internet blocked once set up (labPcOffline), like an offline lab PC.
//   user PC  Windows 11, a researcher reading results from the server's share.
//   server   RHEL 9, SSH (oeleo's target) and a Samba share of the same folder.
//
// Only allowedSourceIp can reach RDP/SSH. All VMs shut down every evening.

@description('Short name put in front of every resource name.')
param prefix string = 'oeleolab'

param location string = resourceGroup().location

@description('Your public IP or CIDR range; the only source allowed to RDP/SSH in.')
param allowedSourceIp string

param adminUsername string = 'labadmin'

@description('Password for labadmin on all VMs, and for the lab users (labuser, oeleo).')
@secure()
param adminPassword string

@description('Block outbound internet for the lab PC. deploy.ps1 sets this after installing oeleo.')
param labPcOffline bool = false

param windowsVmSize string = 'Standard_B2ms'
param serverVmSize string = 'Standard_B1ms'

@description('Daily shutdown time (HHmm) in shutdownTimeZone.')
param shutdownTime string = '1900'
param shutdownTimeZone string = 'W. Europe Standard Time'

var vnetName = '${prefix}-vnet'
var serverPrivateIp = '10.40.1.10'

var windowsImage = {
  publisher: 'MicrosoftWindowsDesktop'
  offer: 'windows-11'
  sku: 'win11-24h2-ent'
  version: 'latest'
}
var rhelImage = {
  publisher: 'RedHat'
  offer: 'RHEL'
  sku: '9-lvm-gen2'
  version: 'latest'
}

var vms = [
  {
    name: '${prefix}-labpc'
    computerName: 'LABPC'
    os: 'windows'
    privateIp: '10.40.1.20'
  }
  {
    name: '${prefix}-userpc'
    computerName: 'USERPC'
    os: 'windows'
    privateIp: '10.40.1.30'
  }
  {
    name: '${prefix}-server'
    computerName: 'labserver'
    os: 'linux'
    privateIp: serverPrivateIp
  }
]

// Server setup at first boot: user oeleo (SSH password login), the target
// folder, and a Samba share of it. The password goes in base64 so no
// character in it can break the script.
var serverCloudInit = replace(
  loadTextContent('server-cloud-init.yaml'),
  '@PASSWORD_B64@',
  base64(adminPassword)
)

resource subnetNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${prefix}-nsg'
  location: location
  properties: {
    securityRules: [
      {
        name: 'rdp-from-you'
        properties: {
          priority: 100
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: allowedSourceIp
          sourcePortRange: '*'
          destinationAddressPrefixes: [vms[0].privateIp, vms[1].privateIp]
          destinationPortRange: '3389'
        }
      }
      {
        name: 'ssh-from-you'
        properties: {
          priority: 110
          direction: 'Inbound'
          access: 'Allow'
          protocol: 'Tcp'
          sourceAddressPrefix: allowedSourceIp
          sourcePortRange: '*'
          destinationAddressPrefix: serverPrivateIp
          destinationPortRange: '22'
        }
      }
    ]
  }
}

// Extra NSG on the lab PC's network card: no internet once set up. Traffic to
// the server (inside the virtual network) and replies to your RDP still work.
resource labPcNsg 'Microsoft.Network/networkSecurityGroups@2024-05-01' = {
  name: '${prefix}-labpc-nsg'
  location: location
  properties: {
    securityRules: labPcOffline
      ? [
          {
            name: 'no-internet'
            properties: {
              priority: 100
              direction: 'Outbound'
              access: 'Deny'
              protocol: '*'
              sourceAddressPrefix: '*'
              sourcePortRange: '*'
              destinationAddressPrefix: 'Internet'
              destinationPortRange: '*'
            }
          }
        ]
      : []
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: vnetName
  location: location
  properties: {
    addressSpace: {
      addressPrefixes: ['10.40.0.0/16']
    }
    subnets: [
      {
        name: 'lab'
        properties: {
          addressPrefix: '10.40.1.0/24'
          networkSecurityGroup: {
            id: subnetNsg.id
          }
        }
      }
    ]
  }
}

resource publicIps 'Microsoft.Network/publicIPAddresses@2024-05-01' = [
  for vm in vms: {
    name: '${vm.name}-ip'
    location: location
    sku: {
      name: 'Standard'
    }
    properties: {
      publicIPAllocationMethod: 'Static'
    }
  }
]

resource nics 'Microsoft.Network/networkInterfaces@2024-05-01' = [
  for (vm, i) in vms: {
    name: '${vm.name}-nic'
    location: location
    properties: {
      networkSecurityGroup: i == 0 ? { id: labPcNsg.id } : null
      ipConfigurations: [
        {
          name: 'ipconfig1'
          properties: {
            subnet: {
              id: vnet.properties.subnets[0].id
            }
            privateIPAllocationMethod: 'Static'
            privateIPAddress: vm.privateIp
            publicIPAddress: {
              id: publicIps[i].id
            }
          }
        }
      ]
    }
  }
]

resource virtualMachines 'Microsoft.Compute/virtualMachines@2024-07-01' = [
  for (vm, i) in vms: {
    name: vm.name
    location: location
    properties: {
      hardwareProfile: {
        vmSize: vm.os == 'windows' ? windowsVmSize : serverVmSize
      }
      // Windows 11 client images need a Windows client licence (e.g. Microsoft 365 E3/E5).
      licenseType: vm.os == 'windows' ? 'Windows_Client' : null
      securityProfile: {
        securityType: 'TrustedLaunch'
        uefiSettings: {
          secureBootEnabled: true
          vTpmEnabled: true
        }
      }
      osProfile: {
        computerName: vm.computerName
        adminUsername: adminUsername
        adminPassword: adminPassword
        customData: vm.os == 'linux' ? base64(serverCloudInit) : null
        linuxConfiguration: vm.os == 'linux'
          ? {
              disablePasswordAuthentication: false
            }
          : null
      }
      storageProfile: {
        imageReference: vm.os == 'windows' ? windowsImage : rhelImage
        osDisk: {
          createOption: 'FromImage'
          managedDisk: {
            storageAccountType: 'StandardSSD_LRS'
          }
          deleteOption: 'Delete'
        }
      }
      networkProfile: {
        networkInterfaces: [
          {
            id: nics[i].id
          }
        ]
      }
    }
  }
]

resource shutdownSchedules 'Microsoft.DevTestLab/schedules@2018-09-15' = [
  for (vm, i) in vms: {
    name: 'shutdown-computevm-${vm.name}'
    location: location
    properties: {
      status: 'Enabled'
      taskType: 'ComputeVmShutdownTask'
      dailyRecurrence: {
        time: shutdownTime
      }
      timeZoneId: shutdownTimeZone
      targetResourceId: virtualMachines[i].id
    }
  }
]

// Holds the installer while deploy.ps1 sets up the lab PC.
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${replace(prefix, '-', '')}${uniqueString(resourceGroup().id)}', 24)
  location: location
  sku: {
    name: 'Standard_LRS'
  }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
  }
}

output storageAccount string = storage.name
output serverPrivateIp string = serverPrivateIp
output vmNames array = [for vm in vms: vm.name]
output publicIps array = [for (vm, i) in vms: publicIps[i].properties.ipAddress]
