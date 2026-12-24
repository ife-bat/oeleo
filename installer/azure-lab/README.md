# Simulated oeleo lab in Azure

Three VMs on one private network, set up by one script and deleted by another:

| VM | What it plays | Set up with |
|----|---------------|-------------|
| `oeleolab-labpc` (Windows 11) | Instrument PC: oeleo from the offline installer, SYSTEM task every 5 minutes, a fake cycler writing `C:\data\raw\cell_NNN.res`, operator account `labuser` (standard user). Internet blocked once set up. | `labpc-setup.ps1` |
| `oeleolab-userpc` (Windows 11) | Researcher's PC: `labuser`, a desktop shortcut to the server share. | `userpc-setup.ps1` |
| `oeleolab-server` (RHEL 9) | File server: user `oeleo` (SSH, oeleo's target), files in `/srv/oeleo/raw`, Samba share `\\10.40.1.10\raw` of the same folder. | `server-cloud-init.yaml` |

Network `10.40.1.0/24`: server `.10`, lab PC `.20`, user PC `.30`. The VMs have
no public IPs (IFE's Azure policy forbids them); you connect with Azure Bastion
Developer, which is free and runs RDP/SSH in the browser from the Azure portal,
one session at a time. One password for `labadmin`, `labuser` and `oeleo` on
all machines, chosen when you deploy.

## Cost

Everything is in one resource group (`oeleo-lab`), so deleting it stops all costs.
Prices in Norway East (Azure retail prices, December 2026):

- Windows VMs, `Standard_B2ms`: about NOK 1.04 per hour each (Windows 11 runs
  on your organization's Windows client licence, `licenseType: Windows_Client`).
- Server, `Standard_B1ms`: NOK 0.26 per hour, plus the RHEL licence.
- Disks cost a little even when the VMs are stopped. Bastion Developer is free.

All VMs shut down every day at 19:00 (W. Europe time). Roughly NOK 40 for a
working day with everything running, and NOK 10–15 per day while stopped.

## Create it

You need the installer: download the `oeleo-setup` artifact (a zip) from the
latest "Windows installer" run on GitHub Actions.

In [Azure Cloud Shell](https://portal.azure.com/#cloudshell/) (PowerShell),
upload the zip with the Upload button, then:

```powershell
git clone https://github.com/ife-bat/oeleo.git
cd oeleo/installer/azure-lab
./deploy.ps1 -Setup ~/oeleo-setup.zip
```

Or on your own PC with the Azure CLI (`az login` first). Options:
`-ResourceGroup`, `-Location` (default `norwayeast`, must offer Bastion
Developer), `-ShutdownTime 2100`, `-Online` (keep internet on the lab PC),
`-Password` (otherwise asked for).

It takes 20–30 minutes and prints a portal link per VM at the end.

## Use it

Open a VM in the [Azure portal](https://portal.azure.com) and choose
Connect > Bastion, then sign in with the lab password.

- Connect to the lab PC as `labuser`: the status page is on the desktop and Start
  menu. Press "Run now", or wait for the 5-minute task.
- Connect to the server as `labadmin` and `ls -l /srv/oeleo/raw` to see files arrive.
- Connect to the user PC and open "Lab server share" (user `oeleo`).
- Connect to the lab PC as `labadmin` to change settings ("Edit as administrator",
  UAC and Notepad), upgrade oeleo, or look at
  `C:\Program Files\oeleo\data\logs\oeleo.log`.

## Delete it

```powershell
./deploy.ps1 -Remove
```

## What this lab does not show

- A Windows domain: the lab PC is standalone, so a SYSTEM task copying to an
  SMB share as the computer account (`DOMAIN\PCNAME$`) is not tested. oeleo
  copies over SSH here. The share with a login (`share_username` and
  `OELEO_SHARE_PASSWORD`) can be tested against `\\10.40.1.10\raw`, and was in
  December 2026: it copied all files, also after a reboot.
- Real instrument software, company proxies and TLS inspection.

## Can go wrong

- **Windows 11 image refused**: your subscription needs eligible Windows client
  licences (Microsoft 365 E3/E5 or similar).
- **Storage key access refused** by company policy: the installer upload uses
  the storage account key. Ask for the policy exception, or copy the installer
  to the lab PC over Bastion and run `labpc-setup.ps1` there by hand.
- **Quota**: the lab needs 5 B-series vCPUs in the region.
