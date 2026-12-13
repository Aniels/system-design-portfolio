export function appOrigin({ CONTAINER_APP_NAME, CONTAINER_APP_ENV_DNS_SUFFIX }) {
  const label = /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/;
  const suffix = CONTAINER_APP_ENV_DNS_SUFFIX?.split('.');
  if (!label.test(CONTAINER_APP_NAME ?? '') || !suffix || suffix.length < 2 ||
      !suffix.every(part => label.test(part))) {
    throw new Error('Missing or invalid Container Apps name and DNS suffix');
  }
  return `https://${CONTAINER_APP_NAME}.${CONTAINER_APP_ENV_DNS_SUFFIX}`;
}
