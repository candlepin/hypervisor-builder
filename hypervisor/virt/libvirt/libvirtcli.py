import os
import random
import re
import time

from hypervisor import FailException, logger
from hypervisor.ssh import SSHConnect
from hypervisor.virt import first_ipv4


class LibvirtCLI:
    def __init__(self, server, ssh_user, ssh_passwd):
        """
        Collect libvirt information, provide Host add/delete and
        Guest add/delete/start/stop/suspend/resume functions
        via virsh Command line
        :param server: the ip for the libvirt server
        :param ssh_user: the ssh user for the libvirt server
        :param ssh_passwd: the ssh password for the libvirt server
        """
        self.server = server
        self.ssh_user = ssh_user
        self.ssh_passwd = ssh_passwd
        self.ssh = SSHConnect(self.server, user=self.ssh_user, pwd=self.ssh_passwd)

    def host_uuid(self):
        """
        Get uuid for libvirt host
        :return: uuid for libvirt host
        """
        cmd = "virsh capabilities |grep '<uuid>'"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and "uuid" in output:
            uuid = re.findall(r"<uuid>(.*?)</uuid>", output)[-1].strip()
            logger.info(f"Succeeded to get libvirt host({self.server}) uuid is: {uuid}")
            return uuid
        else:
            logger.error(f"Failed to check libvirt host({self.server}) uuid")
            return None

    def host_version(self):
        """
        Get version for libvirt host
        :return: version for libvirt host
        """
        cmd = "virsh version |grep 'Running hypervisor'"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and "QEMU" in output:
            version = output.split("QEMU")[-1].strip()
            logger.info(
                f"Succeeded to get libvirt host({self.server}) version is: {version}"
            )
            return version
        else:
            logger.error(f"Failed to get libvirt host({self.server}) version")
            return None

    def host_cpu(self):
        """
        Get version for libvirt host
        :return: version for libvirt host
        """
        cmd = "virsh nodeinfo  |grep 'CPU socket(s)'"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and "CPU socket(s)" in output:
            cpu = output.split(":")[1].strip()
            logger.info(f"Succeeded to get libvirt host({self.server}) cpu : {cpu}")
            return cpu
        else:
            logger.error(f"Failed to get libvirt host({self.server}) cpu")
            return None

    def guest_search(self, guest_name):
        """
        Search the specific guest, return the expected attributes
        :param guest_name: name for the specific guest
        :return: guest attributes, exclude guest_name, guest_ip, guest_uuid ...
        """
        guest_msgs = {
            "guest_name": guest_name,
            "guest_ip": self.guest_ip(guest_name),
            "guest_uuid": self.guest_uuid(guest_name),
            "guest_state": self.guest_status(guest_name),
            "host_uuid": self.host_uuid(),
            "host_version": self.host_version(),
            "host_cpu": self.host_cpu(),
        }
        return guest_msgs

    def guest_exist(self, guest_name):
        """
        Check if the esx guest exists
        :param guest_name: the name for the guest
        :return: guest exists, return True, else, return False.
        """
        cmd = f"virsh  dominfo {guest_name} | grep '^Name'"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and guest_name in output:
            logger.info(f"libvirt({self.server}) guest {guest_name} is exist")
            return True
        else:
            logger.info(f"libvirt({self.server}) guest {guest_name} is not exist")
            return False

    def guest_uuid(self, guest_name):
        """
        Get uuid for libvirt guest
        :param guest_name: the guest name for libvirt guest
        :return: uuid for libvirt guest
        """
        cmd = f"virsh domuuid {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and output is not None:
            uuid = output.strip()
            logger.info(f"Succeeded to get libvirt({self.server}) guest uuid: {uuid}")
            return uuid
        else:
            logger.error(f"Failed to check libvirt({self.server}) guest uuid")
            return None

    def guest_status(self, guest_name):
        """
        Get the status for the guest
        :param guest_name: name for the specific guest
        :return: the status for the guest
        """
        cmd = f"virsh  domstate {guest_name}"
        ret, output = self.ssh.runcmd(
            cmd,
        )
        if not ret and output.strip() is not None and output.strip() != "":
            status = output.strip()
            logger.info(f"libvirt({self.server}) guest status is: {status}")
            return status
        else:
            logger.info(f"Failed to check libvirt({self.server}) guest status")
            return "false"

    def guest_mac(self, guest_name):
        """
        Get the mac address for the guest
        :param guest_name: name for the specific guest
        :return: the mac address for the guest
        """
        cmd = f"virsh dumpxml {guest_name} | grep 'mac address'"
        ret, output = self.ssh.runcmd(cmd)
        if not ret:
            mac_addr = re.findall(r"mac address='(.*?)'", output)[0]
            if mac_addr is not None or mac_addr != "":
                logger.info(
                    f"Succeeded to get libvirt({self.server}) guest mac: {mac_addr}"
                )
                return mac_addr
        else:
            logger.error(f"Failed to get libvirt({self.server}) guest mac address")
            return None

    def guest_ip(self, guest_name):
        """
        Get the guest ip by asking the libvirt management plane for the
        guest's current address: the qemu guest agent first (it does not
        depend on the ARP cache), the hypervisor's ARP table as the
        fallback for guests without an agent. This replaces the former
        nmap -sP subnet scan, which needed nmap installed on the
        hypervisor and walked the whole subnet to match the guest MAC.
        The guest name is untrusted input: it rides the ssh session's
        stdin into a fixed remote command, never the command string.

        Selection semantics (changed from the former code): the first
        IPv4 address the plane reports is returned, in domifaddr's own
        interface order (the agent source is queried first, the ARP
        fallback only when it reports nothing usable) -- IPv6, loopback
        and IPv4 link-local addresses are skipped. On a multi-NIC
        guest, whichever interface domifaddr lists first wins; there
        is no routability preference. The former scan instead matched
        the guest MAC against a walk of the whole subnet and returned
        whatever address that (possibly stale) match produced.
        :param guest_name: name for the specific guest
        :return: the guest ip, or None when it cannot be discovered
        """
        for source in ("agent", "arp"):
            # Fixed command string: the remote shell expands "$dom",
            # the local side never interpolates the guest name.
            cmd = f'read -r dom; virsh domifaddr "$dom" --source {source}'
            try:
                ret, output = self.ssh.runcmd(
                    cmd,
                    if_stdout=True,
                    input_text=f"{guest_name}\n",
                    timeout=60,
                )
            except FailException:
                # A timed-out source is a failed discovery, not a run
                # abort: try the fallback, then report no ip.
                continue
            ip = first_ipv4(output)
            if ip:
                logger.info(
                    f"Succeeded to get libvirt({self.server}) guest ip "
                    f"({ip}) via domifaddr --source {source}"
                )
                return ip
        logger.error(f"Failed to get libvirt({self.server}) guest ip")
        return None

    def get_gateway(self, host_ip):
        """
        Get the gateway by ip route command
        :param host_ip: the ip for the libvirt host
        :param host_user: the ssh username for the libvirt host
        :param host_pwd: the ssh password for the libvirt host
        :return: the gateway for host
        """
        cmd = f"ip route | grep {host_ip} | grep /"
        ret, output = self.ssh.runcmd(cmd)
        if not ret and output is not None and output != "":
            output = output.strip().split(" ")
            if len(output) > 0:
                gateway = output[0]
                return gateway
        else:
            logger.error(f"Failed to get gateway({host_ip})")
            return None

    def get_guest_mac(self, guest_name):
        """
        Get the mac address for the guest
        :param guest_name: name for the specific guest
        :return: the mac address for the guest
        """
        cmd = f"virsh dumpxml {guest_name} | grep 'mac address'"
        ret, output = self.ssh.runcmd(cmd)
        if ret == 0:
            mac_addr = re.findall(r"mac address='(.*?)'", output)[0]
            if mac_addr is not None or mac_addr != "":
                logger.info(
                    f"Succeeded to get libvirt({self.server}) guest mac: {mac_addr}"
                )
                return mac_addr
        else:
            logger.error(f"Failed to get libvirt({self.server}) guest mac address")
            return None

    def guest_autostart(self, guest_name):
        """
        Autostart a virtual machines.
        :param guest_name: the virtual machines you want to auto start.
        :return: set up successfully, return True, else, return False.
        """
        cmd = f"virsh autostart {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        if not ret:
            logger.info(f"Succeeded to auto start libvirt({self.server}) guest")
        else:
            logger.info(f"Failed to auto start libvirt({self.server}) guest")

    def guest_start(self, guest_name):
        """
        Power on virtual machines.
        :param guest_name: the virtual machines you want to power on.
        :return: power on successfully, return True, else, return False.
        """
        cmd = f"virsh --connect qemu:///system start {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        if "Failed to connect socket to '/var/run/libvirt/virtlogd-sock'" in output:
            cmd = "systemctl start virtlogd.socket"
            self.ssh.runcmd(cmd)
            cmd = f"virsh --connect qemu:///system start {guest_name}"
            self.ssh.runcmd(cmd)
            time.sleep(10)
        if self.guest_status(guest_name) == "running":
            logger.info(f"Succeeded to start libvirt({self.server}) guest")
            return True
        else:
            logger.error(f"Failed to start libvirt({self.server}) guest")
            return False

    def guest_stop(self, guest_name):
        """
        Power off virtual machines.
        :param guest_name: the virtual machines you want to power off.
        :return: stop successfully, return True, else, return False.
        """
        cmd = f"virsh shutdown {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        time.sleep(5)
        if not ret and self.guest_status(guest_name) == "shut off":
            logger.info(f"Succeeded to shutdown libvirt({self.server}) guest")
            return True
        else:
            logger.error(f"Failed to shutdown libvirt({self.server}) guest")
            return False

    def guest_suspend(self, guest_name):
        """
        Suspend virtual machines.
        :param guest_name: the virtual machines you want to suspend.
        :return: suspend successfully, return True, else, return False.
        """
        cmd = f"virsh suspend {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        time.sleep(5)
        if not ret and self.guest_status(guest_name) == "paused":
            logger.info(f"Succeeded to pause libvirt({self.server}) guest")
            return True
        else:
            logger.error(f"Failed to pause libvirt({self.server}) guest")
            return False

    def guest_resume(self, guest_name):
        """
        Resume virtual machines.
        :param guest_name: the virtual machines you want to resume.
        :return: resume successfully, return True, else, return False.
        """
        cmd = f"virsh resume {guest_name}"
        ret, output = self.ssh.runcmd(cmd)
        time.sleep(10)
        if not ret and self.guest_status(guest_name) == "running":
            logger.info(f"Succeeded to resume libvirt({self.server}) guest")
            return True
        else:
            logger.error(f"Failed to resume libvirt({self.server}) guest")
            return False

    def guest_add(self, guest_name, image_url, xml_url, image_path, xml_path):
        """
        Create virtual machine
        :param guest_name:
        :return:
        """
        if self.guest_exist(guest_name):
            self.guest_delete(guest_name)
        self.guest_image_download(guest_name, image_url, xml_url, image_path, xml_path)
        for _i in range(5):
            if self.guest_exist(guest_name):
                logger.info(f"Succeeded to add libvirt({self.server}) guest")
                self.guest_autostart(guest_name)
                return self.guest_start(guest_name)
            logger.warning("no libvirt guest found, try to search again...")
            time.sleep(15)
        logger.error("Failed to create libvirt guest")
        return False

    def guest_delete(self, guest_name):
        """
        Delete virtual machine
        :param guest_name: the virtual machines you want to delete.
        :return: Delete successfully, return True, else, return False
        """
        logger.info(f"Start to delete libvirt({self.server}) guest")
        cmd = f"virsh destroy {guest_name}; virsh undefine {guest_name}"
        self.ssh.runcmd(cmd)
        if self.guest_exist(guest_name):
            logger.error(f"Failed to delete libvirt({self.server}) guest")
            return False
        else:
            logger.info(f"Succeeded to delete libvirt({self.server}) guest")
            return True

    def guest_image_download(
        self, guest_name, image_url, xml_url, image_path, xml_path
    ):
        """
        Download the guest image
        :param guest_name:  the name of guest
        :param image_url: the url link of guest image
        :param xml_url: the xml file url link of guest
        :param image_path: the path of the image
        :param xml_path: the path of the xml file
        :return:
        """
        guest_image = f"{image_path}/{guest_name}.qcow2"
        guest_xml = f"{xml_path}/{guest_name}.xml"
        if self.url_validation(image_url) is False:
            logger.error("image_url is not available")
            return False
        if self.url_validation(xml_url) is False:
            logger.error("xml_url is not available")
        if self.guest_image_exist(guest_name, image_path, xml_path) is False:
            cmd = (
                f"rm -f {guest_xml}; rm -rf {image_path}; mkdir -p {image_path}; "
                f"chmod a+rwx {image_path}"
            )
            self.ssh.runcmd(cmd)
            for _i in range(5):
                cmd = f"curl -L {image_url} -o {guest_image}"
                ret, output = self.ssh.runcmd(cmd)
                if ret == 0:
                    break
                logger.warning("Failed to download libvirt image, try again...")
            for _i in range(5):
                cmd = f"curl -L {xml_url} -o {guest_xml}"
                ret, output = self.ssh.runcmd(cmd)
                if ret == 0:
                    break
                logger.warning("Failed to download libvirt xml file, try again...")
            cmd = (
                f"sed -i -e 's|<name>.*</name>|<name>{guest_name}</name>|g' {guest_xml}"
            )
            self.ssh.runcmd(cmd)
            cmd = f"sed -i -e 's|<source file=.*/>|<source file=\"{guest_image}\"/>|g' {guest_xml}"
            self.ssh.runcmd(cmd)
            guest_mac = self.randomMAC()
            cmd = f"sed -i -e 's|<mac address=.*/>|<mac address=\"{guest_mac}\"/>|g' {guest_xml}"
            self.ssh.runcmd(cmd)
            if self.rhel_version() == "9":
                cmd = f"sed -i -e 's|<graphics type=.* |<graphics type=\"vnc\" |g' {guest_xml}"
                self.ssh.runcmd(cmd)
        cmd = f"virsh define {guest_xml}"
        self.ssh.runcmd(cmd)
        logger.info(f"Succeeded to download libvirt image to {self.server}")

    def guest_image_exist(self, guest_name, image_path, xml_path):
        """
        Identify if the image of guest exist
        :param guest_name: the name of guest
        :param image_path: the path of image
        :param xml_path: the path of xml file
        :return: if image exist, return True, else, return False
        """
        guest_image = f"{image_path}/{guest_name}.qcow2"
        guest_xml = f"{xml_path}/{guest_name}.xml"
        cmd = f"ls {guest_image}; ls {guest_xml}"
        ret, output = self.ssh.runcmd(cmd)
        if ret == 0 and "No such file or directory" not in output:
            logger.info(f"libvirt image and xml exist in {self.server}")
            return True
        else:
            logger.info(f"libvirt image and xml not exist in {self.server}")
            return False

    def url_validation(self, url):
        """
        Identify if the url is valid
        :param url: the url link
        :return: if the url is valid, return true; Else, return False
        """
        cmd = f"if ( curl -o/dev/null -sfI '{url}' ); then echo 'true'; else echo 'false'; fi"
        output = os.popen(cmd).read()
        return output.strip() == "true"

    def randomMAC(self):
        """
        Generate the Mac address randomly
        :return: Mac dress
        """
        mac = [
            0x06,
            random.randint(0x00, 0x2F),
            random.randint(0x00, 0x3F),
            random.randint(0x00, 0x4F),
            random.randint(0x00, 0x8F),
            random.randint(0x00, 0xFF),
        ]
        return ":".join(map(lambda x: f"{x:02x}", mac))

    def rhel_version(self):
        """
        Get the version of the RHEL system
        :return: the version of the RHEL system
        """
        cmd = "cat /etc/redhat-release"
        ret, output = self.ssh.runcmd(cmd)
        if ret == 0 and output is not None:
            m = re.search(r"(?<=release )\d", output)
            rhel_ver = m.group(0)
            return str(rhel_ver)
        else:
            logger.error(f"Unknown rhel release: {output.strip()} ({self.server})")
