import { authorizedRequest } from "../../../api/apiClient";

export type TradingEnvironment = "real" | "demo";

export type CompanyCredentials = {
  appKey: string;
  appSecret: string;
  accountNumber: string;
};

export interface AccountConnectRequest {
  ibId: number;
  tradingEnvironment: TradingEnvironment;
  accountNumber: string;
  appKey: string;
  secretKey: string;
}

export interface AccountConnectResponse {
  accountId: number;
  ibId: number;
  tradingEnvironment: TradingEnvironment;
}

export async function requestCompanyConnection(
  request: AccountConnectRequest,
): Promise<AccountConnectResponse> {
  return authorizedRequest<AccountConnectResponse>("/v1/accounts", {
    method: "POST",
    body: JSON.stringify(request),
  });
}
