export const REPO = 'https://github.com/blackshrub/ingotsql';
export const file = (path: string) => `${REPO}/blob/main/${path}`;
export const raw = (name: string) => file(`evidence/${name}`);
