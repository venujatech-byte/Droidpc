# DroidPC Android development identity

Run this step only on a dedicated, revision-locked LineageOS 20 source tree
after applying the reviewed Waydroid guest patches. It never edits image
archives or changes the host runtime.

~~~sh
python3 android/customize/apply.py --android-root /path/to/guest-source
# After building, before packaging:
python3 android/customize/apply.py --verify-product-out /path/to/product-output
~~~

The transform recognizes the expected upstream Makefile blocks or their exact
already-customized form. It refuses missing, changed or duplicate relevant
definitions before writing any files. If upstream changes, review the pinned
diff and update the transform; do not skip this check. The builder's source
manifest lock is still required. Tests:
~~~sh
python3 -m unittest discover -s android/customize -p 'test_*.py'
~~~

## What changes and what stays upstream

- Guest-facing brand, manufacturer and model are DroidPC. The system partition
  declares these values and explicitly sets the three generic Android properties:
  without explicit values, Android init can prefer product or vendor properties
  over system properties. Waydroid additionally [imports its vendor property file
  last][prop-import], so check the live values after host-specific setup.
- The [upstream x86_64 product name][target], device identifier, vendor brand
  ('waydroid'), HAL/Binder namespaces, upstream app IDs and source credits stay
  intact. The host reads the vendor brand from the vendor partition. Android's
  source is not renamed or represented as originally written by DroidPC.
- Neither upstream updater is installed by the expected product declarations.
  Without this change, [WaydroidUpdater][waydroid-updater] overrides the
  [inherited LineageOS Updater][lineage-updater]; removing only the former is
  insufficient. No DroidPC OTA service is added in this phase.
- Verification checks staged system and vendor identity and rejects known paths
  for either updater, Google apps/Play Services, Widevine and proprietary ARM
  translation. It is a smoke check, not a complete inventory and not a license
  determination. Verify the packaged image and check live guest properties,
  About screen and installed package IDs at the boot gate. Do not add a GApps,
  Widevine or proprietary native-bridge overlay to this image.

## Provenance and publication

This is an **unofficial development build**, based on LineageOS and Waydroid's
Android guest work. The supplied Waydroid archives are not relabelled or treated
as DroidPC releases. Branding does not grant rights to third-party software or
marks. Keep upstream attribution and license texts, including applicable
Android image notices, and show the upstream bases in the release materials
without implying endorsement.

The Apache-2.0 licence of the DroidPC host does not relicense the guest. Android
guest sources use multiple licences, and the [Waydroid Linux host][host] is
GPLv3. Before distribution, inventory the final installed components and
prebuilts and retain their licences/notices, exact revisions, changes and
required corresponding source and build scripts. Resolve unknown redistributable
rights before shipping. See [Waydroid licensing][waydroid-licensing] and
[Android source licensing][aosp-licensing].

A userdebug image can include public test keys. It is not suitable for public
release or production use. The upstream SDK 33 patches also [turn off ADB
authentication][adb-auth]; do not expose ADB, and require a reviewed production
debug and network policy before release. Public distribution needs private
release signing
(including applicable APK/APEX and update verification keys), an authenticated
image/update manifest, and a tested data migration path. Do not store private
keys in source control, patch files or build artifacts. See [Android's release
signing guide][signing].

[target]: https://github.com/waydroid/android_device_waydroid_waydroid/blob/lineage-20/waydroid_x86_64/lineage_waydroid_x86_64.mk
[waydroid-updater]: https://github.com/waydroid/android_packages_apps_WaydroidUpdater/blob/lineage-20/Android.bp
[lineage-updater]: https://github.com/LineageOS/android_vendor_lineage/blob/lineage-20.0/config/common.mk#L104-L112
[host]: https://github.com/waydroid/waydroid
[waydroid-licensing]: https://waydro.id/licensing.html
[aosp-licensing]: https://source.android.com/docs/setup/contribute/licenses
[signing]: https://source.android.com/docs/core/ota/sign_builds
[prop-import]: https://github.com/waydroid/android_vendor_waydroid/blob/lineage-20/waydroid-patches/base-patches-33/system/core/0015-init-Import-waydroid.prop-last.patch
[adb-auth]: https://github.com/waydroid/android_vendor_waydroid/blob/lineage-20/waydroid-patches/base-patches-33/vendor/lineage/0003-lineage-Disable-adb-secure.patch
