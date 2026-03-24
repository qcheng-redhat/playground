import random
import time

import six

from virttest import data_dir, qemu_storage, utils_package
from provider import backup_utils, job_utils
from provider.blockdev_mirror_wait import BlockdevMirrorWaitTest
from provider.storage_benchmark import generate_instance


class BlockdevMirrorCompareDisksizeTest(BlockdevMirrorWaitTest):
    """Pause VM immediately after starting block-mirror with background fio test"""

    def fio_run_bg(self):
        fio_options = self.params.get("fio_options")
        if fio_options:
            if "refill_buffers" not in fio_options:
                fio_options += " --refill_buffers"
            self.test.log.info("Start to run fio")
            self.fio = generate_instance(self.params, self.main_vm, "fio")
            fio_run_timeout = self.params.get_numeric("fio_timeout", 2400)
            self.fio.run(fio_options, fio_run_timeout)

    def remove_files_from_system_image(self, tmo=60):
        """Remove testing files from system image"""
        tag_dir_list = [
            (t, d[1]) for t, d in six.iteritems(self.disks_info) if d[0] == "system"
        ]
        if tag_dir_list:
            tag, root_dir = tag_dir_list[0]
            files = ["%s/%s" % (root_dir, f) for f in self.files_info[tag]]
            files.append(
                "%s/%s" % (self.params["mnt_on_sys_dsk"], self.params["file_fio"])
            )
            rm_cmd = "rm -f %s" % " ".join(files)

            self.prepare_main_vm()
            session = self.main_vm.wait_for_login()
            try:
                session.cmd(rm_cmd, timeout=tmo)
            finally:
                session.close()

    def install_stress_ng(self):
        """Install stress-ng in guest"""
        self.test.log.info("Installing stress-ng in guest")
        session = self.main_vm.wait_for_login()
        try:
            sm = utils_package.RemotePackageMgr(session, "stress-ng")
            if not (sm.is_installed("stress-ng") or sm.install()):
                self.test.cancel("Unable to install stress-ng inside guest.")
        finally:
            session.close()

    def run_stress_ng(self):
        """Run stress-ng in guest using the command from cfg"""
        stress_cmd = self.params.get("stress_ng_cmd")
        if stress_cmd:
            self.test.log.info("Running stress-ng command: %s", stress_cmd)
            session = self.main_vm.wait_for_login()
            try:
                # Run the command with an appropriate timeout
                session.cmd(stress_cmd, timeout=120)
            finally:
                session.close()
        else:
            self.test.log.info("No stress_ng_cmd provided, skipping stress-ng")

    def do_test(self):
        self.install_stress_ng()
        self.run_stress_ng()
        self.fio_run_bg()

        try:
            job_ids = []
            for idx, source_node in enumerate(self._source_nodes):
                job_id = backup_utils.blockdev_mirror_nowait(
                    self.main_vm,
                    source_node,
                    self._target_nodes[idx],
                    **self._backup_options[idx]
                )
                job_ids.append(job_id)

            # Immediately pause the VM
            self.test.log.info("Pause the VM immediately after starting the mirror jobs")
            self.main_vm.pause()

            for job_id in job_ids:
                job_utils.wait_until_block_job_completed(self.main_vm, job_id, timeout=900)

            # 5. When the mirror job has completed, compare the source and target image.
            self.test.log.info("Compare the source and target images")
            for idx in range(len(self._source_images)):
                src_tag = self._source_images[idx]
                tgt_tag = self._target_images[idx]

                src_params = self.params.object_params(src_tag)
                tgt_params = self.params.object_params(tgt_tag)
                src_img_obj = qemu_storage.QemuImg(src_params, data_dir.get_data_dir(), src_tag)
                tgt_img_obj = qemu_storage.QemuImg(tgt_params, data_dir.get_data_dir(), tgt_tag)

                src_path = src_img_obj.image_filename
                tgt_path = tgt_img_obj.image_filename

                self.test.log.info("Comparing %s with %s", src_path, tgt_path)
                src_img_obj.compare_images(src_path, tgt_path, force_share=True)

        finally:
            if self.main_vm.is_paused():
                self.main_vm.resume()
            if hasattr(self, "fio"):
                self.fio.clean(force=True)


def run(test, params, env):
    """
    Basic block mirror test with fio and pausing immediately

    test steps:
        1. Start a write stress test in the guest
        2. Start a mirror job
        3. Immediately pause the VM
        4. Wait until the mirror job is ready and complete it
        5. Compare the source and target image

    :param test: test object
    :param params: test configuration dict
    :param env: env object
    """
    mirror_test = BlockdevMirrorCompareDisksizeTest(test, params, env)
    mirror_test.run_test()
